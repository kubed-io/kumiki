"""A method with a decorator counts when its class is in the container."""

from __future__ import annotations

import inspect

import pytest

from kubed.core import App, Command, KubedError, Worker

pytestmark = pytest.mark.unit

LIBRARY = """
from dataclasses import dataclass
from typing import Any
from kubed.core import record
@dataclass(frozen=True)
class Tool:
    name: str
    function: Any
def tool(function):
    record(Tool(function.__name__, function), function.__name__, function)
    return function
"""
HEAD = """
from __future__ import annotations
import asyncio
from typing import Annotated
from kubed.core import *
from kubed.core import App, Command, Field, Label
from toolkit import Tool, tool
SEEN = []
class Db: ...
"""


@pytest.fixture
def make(written):
    """An app of ``source``, and its file."""
    written.load("toolkit", LIBRARY)

    def made(source: str, *modules, **options):
        module = written.load("acme.main", HEAD + inspect.cleandoc(source))
        options = {"version": "1", "autoload": False, **options}
        app = App("acme", file="acme.main", **options)
        for each in modules:
            app.load(each)
        return app, module

    return made


async def call(app, name, /, **given):
    async with app.container.in_call():
        return await (await app.container.get(Command, name))(**given)


async def use(app, tool, **given):
    """Calls a tool as a library does, which knows nothing of methods."""
    (found,) = [e.thing for e in app.container.records(tool.Tool)]
    needs = app.container.needs_of(found.function)
    async with app.container.in_call():
        made = found.function(**given, **await needs.fill())
        return await made if inspect.isawaitable(made) else made


RUN = "@command\nasync def up(workers: Workers): await workers.run()\n"


# -- whatever put the class there ------------------------------------------------------

FLOW = """
class Flow:
    def __init__(self, db: Db): self.db = db
    @command
    def go(self, word: str = "on"): return f"go {word} with {type(self.db).__name__}"
"""
WAYS = {
    "service": "@service" + FLOW,
    "provide": "@provide" + FLOW,
    "client": "@client" + FLOW,
    "commands": '@commands("")' + FLOW,
    "a function": FLOW + "@provide\ndef flow(db: Db) -> Flow: return Flow(db)",
    "a label": FLOW
    + '@provide\ndef flow(db: Db) -> Annotated[Flow, Label("x")]: return Flow(db)',
    "an interface": "class Port: ...\n@provide(symbol=Port)" + FLOW,
}


@pytest.mark.parametrize("source", WAYS.values(), ids=WAYS)
async def test_it_is_a_command_whatever_put_its_class_there(make, source):
    app, _ = make(source)
    assert app.container.names(Command) == ["schema", "validate", "go"]
    assert not app.container.built
    assert await call(app, "go", word="off") == "go off with Db"


async def test_what_the_container_alone_has_counts(make):
    app, module = make(FLOW)
    app.container.provide(module.Flow, module.Flow(module.Db()))
    assert await call(app, "go") == "go on with Db"


async def test_a_module_counts_once_it_is_loaded(make, written):
    plug = written.load(
        "plug.module",
        """
        from kubed.core import KubedModule, command
        from toolkit import tool
        class Plug(KubedModule):
            @command
            def sync(self): return type(self).__name__
            @tool
            async def ask(self, it: str): return it, type(self).__name__
        """,
    )
    app, _ = make("")
    assert app.container.names(Command) == ["schema", "validate"]
    app.load(plug.Plug)
    assert app.container.names(Command) == ["schema", "validate", "sync"]
    assert await call(app, "sync") == "Plug"
    assert await use(app, written.load("toolkit", LIBRARY), it="x") == ("x", "Plug")


async def test_the_object_is_the_one_that_all_share(make):
    app, module = make("""
        @service
        class Flow:
            @command
            def me(self): return self
        @command
        def other(flow: Flow): return flow
    """)
    flow = await app.container.get(module.Flow)
    assert await call(app, "me") is await call(app, "other") is flow


def test_one_that_takes_a_flag_is_built_for_each_call(make, capsys):
    app, module = make("""
        class Tenant:
            def __init__(self, name: Annotated[str, Field(arg="--tenant")] = "main"):
                self.name = name
        @service
        class Flow:
            def __init__(self, tenant: Tenant, other: Other): SEEN.append(tenant.name)
            @command
            def go(self): "Goes on."
        @service
        class Other: ...
        @command
        def uses(flow: Flow): ...
    """)
    for name in ("go", "uses"):
        assert app.run(name, "--tenant", "a") == app.run(name) == 0
    assert module.SEEN == ["a", "main"] * 2
    capsys.readouterr()
    assert app.run("go", "--help") == 0
    said = capsys.readouterr()
    assert "Goes on." in said.out
    assert "--tenant TEXT" in said.out
    assert said.err == ""


# -- what a library records ------------------------------------------------------------


@pytest.mark.parametrize(
    "way", ["@service", "@provide", '@commands("")', "@command('x')"]
)
async def test_both_on_one_method_work(make, written, way):
    app, module = make(f"""
        {way}
        class Flow:
            def __init__(self, db: Db): self.db = db
            def __call__(self): ...
            @command
            @tool
            async def show(self, name: str, db: Db, more: int = 1) -> str:
                "Shows it."
                return f"{{name}} {{more}} {{self.db is db}}"
    """)
    assert await call(app, "show", name="a") == "a 1 True"
    assert await use(app, module, name="b", more=2) == "b 2 True"
    function = app.container.records(module.Tool)[0].thing.function
    needs = app.container.needs_of(function)
    assert [each.name for each in needs.left] == ["name", "more"]
    assert needs.signature.return_annotation is str
    assert (function.__name__, function.__doc__) == ("show", "Shows it.")
    assert "self" not in function.__annotations__


async def test_it_is_of_the_same_kind(make):
    app, module = make("""
        @service
        class Flow:
            @tool
            def one(self): yield 1
            @tool
            async def two(self): yield 2
            @tool
            async def three(self): return 3
            @tool
            @staticmethod
            def four(): return 4
            @tool
            @classmethod
            def five(cls): return cls.__name__
    """)
    made = {e.label: e.thing.function for e in app.container.records(module.Tool)}
    given = {n: await app.container.needs_of(f).fill() for n, f in made.items()}
    assert inspect.isgeneratorfunction(made["one"])
    assert list(made["one"](**given["one"])) == [1]
    assert inspect.isasyncgenfunction(made["two"])
    assert [each async for each in made["two"](**given["two"])] == [2]
    assert inspect.iscoroutinefunction(made["three"])
    assert await made["three"](**given["three"]) == 3
    assert (made["four"](), made["five"]()) == (4, "Flow")
    assert not given["four"] and not given["five"]


async def test_what_the_object_lacks_is_an_error_and_no_argument(make):
    app, module = make("""
        @commands
        class Flow:
            def __init__(self, port: int): ...
            @command
            @tool
            def go(self): ...
    """)
    (found,) = app.container.records(module.Tool)
    needs = app.container.needs_of(found.thing.function)
    assert needs.left == []
    with pytest.raises(KubedError, match="port"):
        await needs.fill()


def test_a_worker_goes_round_on_its_object(make):
    app, module = make(
        RUN
        + """
@service
class Poller:
    def __init__(self, app: Run): self.app, self.rounds = app, 0
    @worker(every=0.001)
    async def poll(self, db: Db):
        self.rounds += 1
        SEEN.append((self.rounds, type(db).__name__))
        if self.rounds == 2: self.app.stop()
"""
    )
    assert app.container.names(Worker) == ["poll"]
    assert app.run("up") == 0
    assert module.SEEN[:2] == [(1, "Db"), (2, "Db")]  # one more may begin meanwhile


def test_a_modules_rounds_do_not_start(make, written, capsys):
    plug = written.load(
        "plug.module",
        "from kubed.core import KubedModule, worker\nclass Plug(KubedModule):\n"
        "    @worker\n    async def spin(self): ...",
    )
    app, _ = make(
        "@command\ndef go(workers: Workers): return workers.list()", plug.Plug
    )
    assert app.run("go") == 0
    assert capsys.readouterr().out == '{\n  "spin": false\n}\n'


# -- whose it is, and what it is called ------------------------------------------------

MODULE = """
from kubed.core import KubedModule, command, provide
from toolkit import tool
class Plug(KubedModule): ...
@provide
class Broker:
    @command
    @tool
    def flush(self): return "the module's"
    @command
    def ping(self): return type(self).__name__
"""


async def test_the_apps_own_goes_before_a_modules(make, written):
    plug = written.load("plug.module", MODULE).Plug
    source = '@service\nclass Mine:\n    @command\n    def flush(self): return "ours"'
    app, _ = make(source, plug)
    assert await call(app, "flush") == "ours"
    assert await call(app, "ping") == "Broker"


async def test_what_replaces_the_class_has_its_methods(make, written):
    plug = written.load("plug.module", MODULE).Plug
    app, module = make(
        """
        from plug.module import Broker
        @provide(symbol=Broker)
        class Mine(Broker):
            flush = None
        """,
        plug,
    )
    assert await call(app, "ping") == "Mine"
    assert "flush" not in app.container.names(Command)
    assert app.container.records(module.Tool) == []


async def test_it_is_removed_and_moved_as_anything_is(make, written):
    plug = written.load("plug.module", MODULE).Plug
    app, module = make('remove(Command, "flush")\nmove(Command, "ping", "pong")', plug)
    assert app.container.names(Command)[-1] == "pong"
    assert await call(app, "pong") == "Broker"
    with pytest.raises(KubedError, match="the app removed it, in acme"):
        await call(app, "flush")
    assert [e.label for e in app.container.records(module.Tool)] == ["flush"]


def test_they_go_when_their_class_is_removed(make, written):
    plug = written.load("plug.module", MODULE).Plug
    app, module = make("from plug.module import Broker\nremove(Broker)", plug)
    assert app.container.names(Command) == ["schema", "validate"]
    assert app.container.records(module.Tool) == []


def test_those_that_are_used_hold_when_a_module_comes_later(make, written):
    plug = written.load("plug.module", MODULE).Plug
    app, module = make("@service\nclass Flow:\n    @tool\n    def go(self): ...")
    (was,) = app.container.records(module.Tool, use=True)
    app.load(plug)
    assert app.container.records(module.Tool, use=True)[-1].thing is was.thing


TWICE = """
class Redis:
    def __init__(self, name): self.name = name
    @command
    def flush(self): return self.name
@provide
def a() -> Annotated[Redis, Label("a")]: return Redis("a")
@provide
def b() -> Annotated[Redis, Label("b")]: return Redis("b")
"""


async def test_a_class_that_is_there_twice_needs_a_default(make):
    app, module = make(TWICE)
    with pytest.raises(KubedError, match=r"twice: .*Redis labelled 'a' and .* 'b'"):
        await call(app, "flush")
    app, module = make(TWICE)
    app.container.set_default(module.Redis, "b")
    assert await call(app, "flush") == "b"


BASE = """
class Base:
    @command
    def go(self): return type(self).__name__
    @worker(every=60)
    def tick(self, app: Run):
        SEEN.append(type(self).__name__)
        if len(SEEN) == 2: app.stop()
@service
class One(Base): ...
"""


async def test_a_base_gives_its_methods_to_each_that_extends_it(make):
    app, _ = make(BASE)
    assert await call(app, "go") == "One"


def test_two_that_extend_one_base_have_one_name_twice(make):
    app, _ = make(RUN + BASE + "@service\nclass Two(Base): ...")
    with pytest.raises(KubedError, match=r"twice: .*One.*Two"):
        app.run("go")
    with pytest.raises(KubedError, match=r"Worker labelled 'tick' twice: .*One.*Two"):
        app.run("up")


TRAITS = """
class Listing:
    def __init__(self, of: Host[object], db: Db): self.of, self.db = of, db
    @command
    @tool
    async def show(self, n: int = 1):
        return f"{n} of {type(self.of).__name__}, {type(self.db).__name__}"
class Other:
    def __init__(self, of: Host[object]): ...
    @command
    def show(self): return "other"
"""


async def test_a_trait_gives_its_methods_too(make):
    app, module = make(TRAITS + "@service\n@traits(Listing)\nclass Flow: ...")
    assert await call(app, "show") == "1 of Flow, Db"
    assert await use(app, module, n=2) == "2 of Flow, Db"


async def test_the_class_goes_before_its_trait(make):
    app, _ = make(
        TRAITS
        + "@service\n@traits(Listing, Other)\nclass Flow:\n"
        + "    def show(self): return 'own'"
    )
    assert await call(app, "show") == "own"


def test_with_commands_a_method_has_one_name(make):
    app, _ = make(
        "@commands\n@service\nclass Flow:\n    @command\n    def go(self): ..."
    )
    assert app.container.names(Command) == ["schema", "validate", "flow go", "flow"]


def test_a_hook_means_it_by_its_name(make):
    app, module = make("""
        @service
        class Flow:
            @command
            def go(self): SEEN.append("go")
        @hook("command:go:before")
        def first(): SEEN.append("first")
    """)
    assert app.run("go") == 0
    assert module.SEEN == ["first", "go"]


def test_service_is_for_a_class(make):
    with pytest.raises(TypeError, match=r"@service is for a class, and not .*@provide"):
        make("@service\ndef flow(): ...")


async def test_a_service_is_there_by_its_type(make):
    app, module = make("@service\nclass Flow: ...")
    assert app.container.knows(module.Flow)
    assert type(await app.container.get(module.Flow)) is module.Flow


# -- a class that is in no container ---------------------------------------------------

NEEDS = r"Flow\.go .*is no Command yet, since nothing puts Flow in the container: write"


def test_a_class_that_nothing_puts_there_is_named(make, capsys, caplog):
    source = "@worker\nasync def w(app: Run): app.stop(); await asyncio.sleep(9)\n"
    app, _ = make(RUN + source + FLOW)
    with pytest.raises(
        KubedError, match=rf"no command 'go': it has schema, validate, up\. .*{NEEDS}"
    ):
        app.run("go")
    assert app.run("--help") == 0
    said = capsys.readouterr()
    assert "write @service above the class" in said.err
    assert "Flow" not in said.out
    assert app.run("up") == 0
    assert "write @service above the class" in caplog.text


def test_it_is_said_below_another_command_and_of_what_extends_a_base(make):
    app, _ = make("""
        class Base:
            @command
            def go(self): ...
        class Flow(Base): ...
        @command("ecs find")
        def find(): ...
    """)
    with pytest.raises(KubedError, match=r"no command 'ecs go': it has find\. .*Flow"):
        app.run("ecs", "go")


RIGHT = {
    **WAYS,
    "slots": "from dataclasses import dataclass\n@service\n@dataclass(slots=True)\n"
    "class Flow:\n    db: Db\n    @command\n    def go(self): ...",
    "a base": FLOW + "@service\nclass Own(Flow): ...",
    "a trait": TRAITS,
    "abstract": """
        import abc
        class Flow(abc.ABC):
            @command
            def go(self): ...
            @abc.abstractmethod
            def name(self): ...
        """,
}


@pytest.mark.parametrize("source", RIGHT.values(), ids=RIGHT)
def test_nobody_is_told_who_did_it_right(make, source):
    app, _ = make(source)
    with pytest.raises(KubedError) as raised:
        app.run("nope")
    assert "@service" not in str(raised.value)
