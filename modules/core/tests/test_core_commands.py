"""A command is a function, a callable class or a method, and whoever gets it calls it."""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap

import pytest
from entrypoint_dists import dist

from kubed.core import App, Arguments, Command, Invalid

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from typing import Annotated
from kubed.config import Field
from kubed.core import Arguments, Command, Container, Label, command, commands
SEEN = []
NAME = Annotated[str, Field(arg="name")]
TENANT = Annotated[str, Field(arg="--tenant", env="ACME_TENANT")]

class Client:
    def __init__(self): SEEN.append("client")
"""
SERVICE = """
class Resource:
    kind = "none"
    def __init__(self, client: Client, tenant: TENANT = "main"): self.tenant = tenant
    @command
    def find(self, name: NAME): return f"{self.tenant}/{self.kind}/{name}"

@commands
class Service(Resource):
    kind = "service"
    @command("scale", "resize")
    async def change(self, name: NAME, to: Annotated[int, Field(arg="--to")], dry: bool = False):
        return f"{self.find(name)} to {to}, {dry}"
"""
STATUS = """
@command
class Status:
    def __init__(self, tenant: TENANT = "main"): self.tenant = tenant
    def __call__(self, loud: Annotated[bool, Field(arg="--loud")] = False):
        return f"{self.tenant} ok" + "!" * loud
"""
DEPLOY = """
@command
async def deploy(
    name: NAME,
    find: Annotated[Command, Label("service find")],
    status: Annotated[Command, Label("status")],
):
    return f"{await find(name)}, {await status()}"
"""
ECS = """
@command
class Ecs:
    def __init__(self, client: Client, cluster: Annotated[str, Field(arg="--cluster")] = "main"):
        self.cluster = cluster
    async def __call__(self, container: Container, args: Arguments):
        what = args.word()
        SEEN.append((self.cluster, what))
        found = await container.get(Command, f"ecs {what}")
        return await found()

@commands("ecs service")
class EcsService:
    def __init__(self, ecs: Ecs): self.ecs = ecs
    @command
    def find(self, name: NAME): return f"{self.ecs.cluster}/{name}"
"""


@pytest.fixture
def make(written):
    def made(*sources: str):
        module = written.load(
            "acme_app.main", HEAD + "\n".join(map(textwrap.dedent, sources))
        )
        return App("acme", file="acme_app.main"), module

    return made


@pytest.fixture
def said(make, capsys):
    """What one line prints, and the exit code."""

    def run(sources, line: str):
        app, _ = make(*sources)
        return app.run(*line.split()), capsys.readouterr().out.strip()

    return run


ALL = (SERVICE, STATUS, DEPLOY, ECS)


@pytest.mark.parametrize(
    ("line", "printed"),
    [
        ("service find bob", "main/service/bob"),
        ("service --tenant x find bob", "x/service/bob"),
        ("service find --tenant x bob", "x/service/bob"),
        ("service find bob --tenant=x", "x/service/bob"),
        ("service scale bob --to 3", "main/service/bob to 3, False"),
        ("service resize bob --to 3", "main/service/bob to 3, False"),
        ("status --loud", "main ok!"),
        ("deploy bob --tenant x", "x/service/bob, x ok"),
        ("ecs service find bob", "main/bob"),
        ("ecs --cluster x service find bob", "x/bob"),
        ("ecs service find bob --cluster x", "x/bob"),
        ("service find -- --bob", "main/service/--bob"),
    ],
)
def test_a_line_runs_whatever_the_command_is_made_of(said, line, printed):
    assert said(ALL, line) == (0, printed)


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ("", "there is no command ''"),
        ("nope", "there is no command 'nope': it has schema, serve, service, status"),
        ("service", "there is no command 'service': it has find, scale, resize"),
        ("service fnd bob", "there is no command 'service fnd'"),
        ("service find", "service find needs NAME"),
        ("service find a b", "service find doesn't take b"),
        ("service find bob --wat", "service find doesn't take --wat"),
        ("service find bob --tena x", "service find doesn't take --tena$"),
        ("service scale bob --to many", "--to: Input should be a valid integer"),
        ("service scale bob --dry", "service scale needs --to"),
        ("ecs", "nothing provides Command labelled 'ecs '"),
        ("ecs --wat service find", "--wat is for nothing that comes before it"),
        ("service --name delete find", "--name is for nothing that comes before it"),
        ("service scale bob --to 3 --no-loud", "service scale doesn't take --no-loud"),
        ("ecs nope", "nothing provides Command labelled 'ecs nope'"),
        ("ecs service nope", "there is no command 'ecs service nope': it has find"),
    ],
)
def test_a_mistake_is_said(make, line, why):
    app, _ = make(*ALL)
    with pytest.raises(Exception, match=r"^" + why.replace("(", r"\(")) as raised:
        app.run(*line.split())
    assert app.report(raised.value) == 2


def test_an_env_var_and_what_code_gives(make, monkeypatch, capsys):
    app, _ = make(SERVICE)
    monkeypatch.setenv("ACME_TENANT", "env")
    app.run("service", "find", "bob")
    app.run("service", "find", "bob", "--tenant", "line")
    app.run("service", "find", name="code")
    app.run("service", "scale", "bob", "--to", "1", dry=True)
    assert capsys.readouterr().out.split("\n")[:4] == [
        "env/service/bob",
        "line/service/bob",
        "env/service/code",
        "env/service/bob to 1, True",
    ]


async def test_code_calls_it_without_knowing_what_it_is(make):
    app, _ = make(*ALL)
    box = app.container
    assert await (await box.get(Command, "service find"))("bob") == "main/service/bob"
    assert await (await box.get(Command, "status"))(loud=True) == "main ok!"
    assert (
        await (await box.get(Command, "deploy"))(name="a") == "main/service/a, main ok"
    )
    await box.aclose()


def test_a_command_gets_another_by_a_word_and_runs_it(make):
    app, module = make(ECS)
    app.run("ecs", "service", "find", "bob", "--cluster", "x")
    assert module.SEEN == ["client", ("x", "service")]


def test_a_function_can_do_the_same_and_run_by_itself(make, capsys):
    app, _ = make("""
        @command
        async def top(container: Container, args: Arguments):
            if not (what := args.word()): return "alone"
            return await (await container.get(Command, f"top {what}"))()
        @command("top low")
        def low(n: Annotated[int, Field(arg="-n")] = 1): return "low" * n
    """)
    app.run("top")
    app.run("top", "low", "-n", "2")
    assert capsys.readouterr().out == "alone\nlowlow\n"


@pytest.mark.parametrize("extra", [["--typo", "x"], ["x"]])
def test_only_who_asks_for_the_arguments_leaves_the_line_open(make, extra):
    app, module = make(
        "@command\ndef idle(box: Container): SEEN.append('ran')",
        """
        class Arguments: ...                       # of the app's own, and no line
        @command
        def rm(args: Arguments): SEEN.append("removed")
    """,
    )
    for name in ("idle", "rm", "serve"):
        with pytest.raises(Invalid, match=f"{name} doesn't take"):
            app.run(name, *extra)
    assert module.SEEN == []


def test_names_of_more_words_are_reached_from_anywhere(written, make, tmp_path, capsys):
    source = "@command('cloud ecs extra')\ndef extra(): return 'extra'"
    written.write("plug", HEAD + MODULE + source)
    dist(tmp_path, "plug", "modules.kubed.io", {"plug": "plug:Plug"})
    app, _ = make("""
        @commands("cloud")
        class Cloud:
            def __init__(self, zone: Annotated[str, Field(arg="--zone")] = "z"): self.zone = zone
            @command
            def whoami(self): return self.zone
        @commands("cloud ecs")
        class Ecs:
            @command
            @staticmethod
            def ping(): return "pong"
            @classmethod
            @command
            def pong(cls): return cls.__name__
        @command("lone word")
        def word(): return "word"
    """)
    for line in (
        "cloud --zone y whoami",
        "cloud ecs ping",
        "cloud ecs pong",
        "cloud ecs extra",
        "lone word",
    ):
        app.run(*line.split())
    assert capsys.readouterr().out.split() == ["y", "pong", "Ecs", "extra", "word"]


MODULE = "from kubed.core import KubedModule\nclass Plug(KubedModule): ...\n"
GROUP = """
class Group:
    def __init__(self, name: Annotated[str, Field(arg="--group", env="ACME_GROUP")] = "main"): self.name = name
class Grouped:
    def __init__(self, group: Group): self.group = group
@commands
class Pod:
    def __init__(self, client: Client, group: Group): self.group = group
    @command
    def list(self): return f"pods of {self.group.name}"
@commands
class Job(Grouped):
    @command
    def list(self): return f"jobs of {self.group.name}"
@commands
class User:
    @command
    def list(self): return "users"
"""


@pytest.mark.parametrize(
    ("line", "printed"),
    [
        ("pod list", "pods of main"),
        ("pod --group x list", "pods of x"),
        ("pod list --group x", "pods of x"),
        ("job --group x list", "jobs of x"),
        ("job list --group x", "jobs of x"),
        ("user list", "users"),
    ],
)
def test_a_flag_is_there_for_whoever_uses_what_owns_it(said, line, printed):
    assert said((GROUP,), line) == (0, printed)


@pytest.mark.parametrize("line", ["user list --group x", "user --group x list"])
def test_a_flag_that_nothing_asks_for_does_not_exist(make, line):
    app, _ = make(GROUP)
    with pytest.raises(Invalid, match="--group"):
        app.run(*line.split())


def test_the_line_is_for_one_run(make):
    app, _ = make(
        "@command\ndef one(a: Annotated[str, Field(arg='-a')] = 'none'): SEEN.append(a)"
    )
    app.run("one", "-a", "x")
    assert Arguments not in app.container.values


async def test_a_class_of_commands_is_there_for_everybody(written, make):
    base = (
        HEAD
        + "@commands('svc')\nclass Svc:\n    def __init__(self, c: Client): ...\n    @command\n    def go(self): return type(self).__name__\n"
    )
    written.load("plug", base)
    app, _ = make("""
        from plug import Svc
        @commands("mine")
        class Mine(Svc): ...
        @commands("other")
        class Other:
            def __init__(self, svc: Svc): self.svc = svc
            @command
            def go(self): return self.svc.go()
    """)
    box = app.container
    assert await (await box.get(Command, "mine go"))() == "Mine"
    assert await (await box.get(Command, "other go"))() == "Svc"
    await box.aclose()


@pytest.mark.parametrize(
    ("definition", "words", "gives"),
    [
        ("n: Annotated[int, Field(3, arg='-n')]", [], 3),
        ("n: Annotated[bool, Field(arg='--on')] = True", ["--no-on"], False),
        ("n: Annotated[bool, Field(arg='--on')] = False", ["--on"], True),
        (
            "n: Annotated[list[int] | None, Field(arg='-n')] = None",
            ["-n", "1", "-n", "2"],
            [1, 2],
        ),
        ("n: Annotated[list[str], Field(arg='n')]", ["a", "b"], ["a", "b"]),
        ("n: Annotated[int, Field(arg='-n --number')]", ["--number=-4"], -4),
        ("n: Annotated[dict, Field(arg='-n')]", ["-n", '{"a": 1}'], {"a": 1}),
        ("n: Annotated[Literal['a', 'b'], Field(arg='-n')]", ["-n", "b"], "b"),
    ],
)
def test_an_input_is_read_by_its_type(make, definition, words, gives):
    app, module = make(
        f"from typing import Literal\n@command\ndef one({definition}): SEEN.append(n)"
    )
    app.run("one", *words)
    assert [gives] == module.SEEN


def test_what_an_input_allows_is_checked(make):
    app, _ = make("@command\ndef one(n: Annotated[int, Field(ge=10, arg='-n')]): ...")
    with pytest.raises(Invalid, match=r"-n: .*greater than or equal to 10"):
        app.run("one", "-n", "3")


def test_several_modules_and_the_app_share_a_word(written, make, capsys):
    app, _ = make(ECS.partition("@commands")[0])
    for name in ("service", "taskdef"):
        body = f"class It:\n    @command\n    def find(self): return {name!r}\n"
        source = f"{HEAD}{MODULE}@commands('ecs {name}')\n{body}"
        app.load(written.load(f"plug_{name}", source).Plug)
    for name in ("service", "taskdef"):  # by the app's own ``ecs``
        assert app.run("ecs", name, "find") == 0
    assert capsys.readouterr().out == "service\ntaskdef\n"
    with pytest.raises(LookupError, match="'ecs taskdef finds': it has find"):
        app.run("ecs", "taskdef", "finds")


def test_a_command_can_get_others_along_the_way(make, capsys):
    app, _ = make(
        SERVICE,
        STATUS,
        """
        @command
        async def all(box: Container, line: Arguments, names: Annotated[list[str], Field(arg="--name")]):
            find = await box.get(Command, "service find")
            status = await box.get(Command, "status")
            return ", ".join([await find(n) for n in names] + [await status(loud=True)])
    """,
    )
    app.run("all", "--name", "a", "--name", "b", "--tenant", "x")
    assert capsys.readouterr().out == "x/service/a, x/service/b, x ok!\n"


async def test_what_takes_from_the_line_is_for_one_call(make):
    app, module = make(ECS)
    box = app.container
    one = await box.get(Command, "ecs service find")
    async with box.in_call():
        service = await box.get(module.EcsService)
        assert await box.get(module.Ecs) is service.ecs  # the same one, in one call
    async with box.in_call():
        assert await box.get(module.Ecs) is not service.ecs
    assert await box.get(module.Client) is await box.get(module.Client)
    assert await one("a") == "main/a"
    await box.aclose()


def test_a_signal_breaks_into_a_command_that_is_not_async(tmp_path):
    (tmp_path / "acme.py").write_text(
        textwrap.dedent("""
        import sqlite3, sys, time
        from kubed.core import App, command, provide
        @provide
        def db() -> sqlite3.Connection: return sqlite3.connect(":memory:")
        @command
        def slow(db: sqlite3.Connection):
            try:
                print(db.execute("select 'began'").fetchone()[0], flush=True)
                time.sleep(60)
            finally: print("cleaned up", flush=True)
        if __name__ == "__main__": sys.exit(App("acme").run("slow"))
    """)
    )
    for number in (signal.SIGINT, signal.SIGTERM):
        process = subprocess.Popen(
            [sys.executable, "acme.py"],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert process.stdout.readline() == "began\n"
        process.send_signal(number)
        said, _ = process.communicate(timeout=5)
        assert said == "cleaned up\n"
        assert process.returncode == 128 + number


def test_a_flag_can_come_more_than_once(make, capsys):
    app, _ = make("""
        @command
        def tag(tags: Annotated[list[str], Field(arg="-t --tag")] = ()): return list(tags)
    """)
    app.run("tag", "-t", "a", "--tag", "b")
    assert capsys.readouterr().out.split() == ["[", '"a",', '"b"', "]"]


def test_a_mark_in_the_wrong_place_is_refused(written):
    with pytest.raises(TypeError, match="A class whose methods are has @commands"):
        written.load(
            "one", HEAD + "@command\nclass A:\n    @command\n    def go(self): ..."
        )
    with pytest.raises(TypeError, match=r"no method of .* has @command"):
        written.load("two", HEAD + "@commands\nclass A:\n    def go(self): ...")
