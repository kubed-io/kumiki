"""An app loads modules. That builds nothing, and only what is loaded counts."""

from __future__ import annotations

import importlib

import pytest
from entrypoint_dists import dist

from kubed.core import App, Command, Container, KubedError, KubedModule, Modules
from kubed.core.errors import BrokenExtension, Missing, Miswired

pytestmark = pytest.mark.unit

GROUP = "modules.kubed.io"
SEEN: list[str] = []

SDK = """
class Client:
    def __init__(self, url="none"): self.url = url
class Orm: ...
class Extra: ...
"""
# A package with its module in module.py, two files, and a sub-module that it doesn't list.
BROKER = {
    "broker.module": """
        from kubed.core import KubedModule, Stopping, before, hook
        from test_core_modules import SEEN
        from . import client, orm, extra
        class Broker(KubedModule):
            def on_load(self): SEEN.append("on_load")
            @before()
            async def start(self): SEEN.append("starting")
            @hook(Stopping)
            def stop(self): SEEN.append("stopping")
    """,
    "broker.client": """
        from collections.abc import AsyncIterator
        from kubed.core import provide
        from sdk import Client
        from test_core_modules import SEEN
        @provide
        async def client() -> AsyncIterator[Client]:
            SEEN.append("opened")
            yield Client("broker")
            SEEN.append("closed")
    """,
    "broker.orm": """
        from kubed.core import command, provide
        from sdk import Client, Orm
        @provide
        def orm(client: Client) -> Orm: return Orm()
        @command
        def purge(client: Client): return f"purged {client.url}"
    """,
    "broker.extra": """
        from kubed.core import KubedModule, provide
        from sdk import Extra
        class More(KubedModule):
            @provide
            def extra(self) -> Extra: return Extra()
    """,
}
MAIN = """
from kubed.core import App, Container, Modules, before, command
from sdk import Client, Extra, Orm
@command
def idle(): return "idle"
@command
def send(client: Client): return client.url
"""


@pytest.fixture
def make(written, tmp_path):
    """An app, beside a broker package that lists its main module."""
    SEEN.clear()
    written.write("sdk", SDK)
    for name, source in BROKER.items():
        written.write(name, source)
    dist(tmp_path, "broker", GROUP, {"broker": "broker.module:Broker"})

    def make(source="", name="acme", **given):
        module = written.load(f"{name}.main", MAIN + source)
        return App(name, file=f"{name}.main", **given), module

    return make


def test_what_is_installed_is_loaded_and_not_built(make, capsys):
    app, _ = make()
    assert SEEN == []
    assert app.run("idle") == 0
    assert SEEN == ["on_load", "starting", "stopping"]
    SEEN.clear()
    assert app.run("send") == 0  # and it isn't loaded again
    assert SEEN == ["starting", "opened", "stopping", "closed"]
    assert app.run("purge") == 0  # a command of a module that is loaded
    assert capsys.readouterr().out == "idle\nbroker\npurged broker\n"


def test_without_autoload_nothing_is_loaded_until_something_says_so(make):
    app, _ = make(autoload=False)
    with pytest.raises(KubedError, match="installed and not loaded: broker"):
        app.run("send")
    assert SEEN == []
    made = app.load("broker")
    assert app.load("broker") is made
    assert app.load(type(made)) is made  # by its class it is the same one
    assert app.modules.installed == ["broker"]
    assert app.run("send") == 0


async def test_importing_is_not_loading(make):
    app, module = make("import broker.module", autoload=False)
    for kind in (module.Client, module.Orm):
        with pytest.raises(Missing, match="and isn't loaded"):
            await app.container.get(kind)
    app.load("broker")
    assert (await app.container.get(module.Client)).url == "broker"
    with pytest.raises(Missing, match="Extra"):  # the sub-module is its own business
        await app.container.get(module.Extra)
    from broker.extra import More

    assert app.load(More).container is app.container
    assert isinstance(await app.container.get(module.Extra), module.Extra)
    await app.container.aclose()


async def test_two_apps_share_nothing_but_what_was_imported(make):
    one, first = make(autoload=False)
    two, second = make(
        "from kubed.core import provide\nclass Own: ...\n"
        "@provide\ndef own() -> Own: return Own()",
        name="other",
        autoload=False,
    )
    assert one.load("broker") is not two.load("broker")
    clients = [await app.container.get(first.Client) for app in (one, two)]
    assert clients[0] is not clients[1]
    await two.container.get(second.Own)
    with pytest.raises(Missing, match="Own"):
        await one.container.get(second.Own)
    three = App("three", file="acme.main", autoload=False)
    SEEN.clear()
    from kubed.core import Stopping

    await three.container.tell(Stopping())  # and is told of nobody else's hooks
    assert SEEN == []
    for app in (one, two):
        await app.container.aclose()


@pytest.mark.parametrize(
    "source",
    [
        """
@before("send")
async def choose(modules: Modules): modules.load("broker")
""",
        """
from kubed.core import provide
class Chooser: ...
@provide
def chooser(modules: Modules) -> Chooser: modules.load("broker"); return Chooser()
@command("late")
async def late(chooser: Chooser, container: Container):
    return (await container.get(Client)).url
""",
    ],
    ids=["before a command", "while something is built"],
)
def test_anything_can_decide(make, capsys, source):
    app, _ = make(source, autoload=False)
    late = "late" in source
    assert app.run("late" if late else "send") == 0
    assert capsys.readouterr().out == "broker\n"
    assert ("starting" in SEEN) is not late  # told of it too, unless that was over


def test_what_the_app_has_goes_before_a_modules_whatever_way_it_came(make):
    app, module = make("""
from kubed.core import KubedModule, provide
from sdk import Client as C
class Mine(KubedModule):
    @provide
    def orm(self) -> Orm: return "a method's"
    def on_load(self):
        self.container.provide(Extra, "given")
@provide
def client() -> C: return C("the app's")
""")
    import asyncio

    async def check():
        app.load("broker")
        assert (await app.container.get(module.Client)).url == "the app's"
        await app.container.aclose()

    asyncio.run(check())


async def test_a_module_gives_things_by_its_methods_and_while_it_is_loaded(
    make, written
):
    plug = written.load(
        "plug",
        """
        from kubed.core import KubedModule, provide
        from sdk import Extra, Orm
        class Base(KubedModule):
            @provide
            def orm(self) -> Orm: return ("base", self)
        class Plug(Base):
            def orm(self) -> Orm: return ("own", self)
            def on_load(self): self.container.provide(Extra, "given")
        """,
    )
    app, module = make(autoload=False)
    made = app.load(plug.Plug)
    assert await app.container.get(module.Orm) == ("own", made)
    assert await app.container.get(module.Extra) == "given"
    ours, _ = make(
        "from kubed.core import provide\n"
        '@provide\ndef extra() -> Extra: return "the app\'s"',
        name="ours",
        autoload=False,
    )
    ours.load(plug.Plug)
    assert await ours.container.get(module.Extra) == "the app's"
    for each in (app, ours):
        await each.container.aclose()


def test_a_failed_load_takes_back_its_own_and_nothing_else(make, written):
    plug = written.load(
        "plug",
        """
        from typing import Annotated
        from kubed.core import CommandStarting, Label, KubedModule, Modules, before
        from sdk import Extra
        from test_core_modules import SEEN
        class Bad(KubedModule):
            def on_load(self):
                self.container.values[Modules].load("broker")
                self.container.provide(Annotated[Extra, Label("a")], "a")
                self.container.provide(Annotated[Extra, Label("b")], "b")
                self.container.set_default(Extra, "a")
                self.container.hook(CommandStarting, told)
                raise ValueError("no")
            @before()
            def too(self): SEEN.append("bad")
        def told(): SEEN.append("bad")
        """,
    )
    app, module = make(autoload=False)
    with pytest.raises(ValueError, match="no"):
        app.load(plug.Bad)
    assert not app.container.knows(module.Extra)
    SEEN.clear()
    assert app.run("send") == 0  # what it loaded was loaded well, and stays
    assert "bad" not in SEEN
    assert "starting" in SEEN


async def test_a_default_of_the_app_goes_before_a_modules(make, written):
    plug = written.load(
        "plug",
        """
        from typing import Annotated
        from kubed.core import Label, KubedModule
        from sdk import Extra
        class Plug(KubedModule):
            def on_load(self):
                for name in "ab":
                    self.container.provide(Annotated[Extra, Label(name)], name)
                self.container.set_default(Extra, "a")
        """,
    )
    app, module = make(autoload=False)
    app.load(plug.Plug)
    assert await app.container.get(module.Extra) == "a"
    ours, _ = make(name="ours", autoload=False)
    ours.container.set_default(module.Extra, "b")
    ours.load(plug.Plug)
    assert await ours.container.get(module.Extra) == "b"


async def test_what_was_missing_before_a_load_is_there_after_it(
    make, written, tmp_path
):
    written.write("ecs", "")
    source = "from kubed.core import provide\nfrom sdk import Extra\n@provide\ndef e() -> Extra: return 'ecs'"
    written.write("ecs.things", source)
    written.write(
        "ecs.module", "from kubed.core import KubedModule\nclass E(KubedModule): ..."
    )
    written.write("ecs.find", "from . import things, module\ndef find(): ...")
    dist(tmp_path, "ecs", "commands.acme.kubed.io", {"ecs find": "ecs.find:find"})
    for name in ("first", "second"):  # the files are imported already for the second
        app, module = make(name=name, autoload=False)
        app.name = "acme"
        app.container.meanings.named[Command].group = "commands.acme.kubed.io"
        with pytest.raises(Missing):
            await app.container.get(module.Extra)
        await app.container.get(Command, "ecs find")
        assert await app.container.get(module.Extra) == "ecs"
        await app.container.aclose()


def test_a_module_listed_by_another_name_of_it_is_not_left(make, written, tmp_path):
    written.write("shop", "from .inner import Shop")
    written.write(
        "shop.inner", "from kubed.core import KubedModule\nclass Shop(KubedModule): ..."
    )
    (written.root / "shop" / "__init__.py").write_text("from .inner import Shop")
    dist(tmp_path, "shop", GROUP, {"shop": "shop:Shop"})
    app, _ = make(autoload=False)
    assert app.modules.left() == ["broker", "shop"]
    app.load("shop")
    assert app.modules.left() == ["broker"]


def test_a_module_that_loads_what_loads_it_back(make, written):
    plug = written.load(
        "plug",
        """
        from kubed.core import KubedModule, Modules
        class One(KubedModule):
            def on_load(self): self.container.values[Modules].load(Two)
        class Two(KubedModule):
            def on_load(self): self.container.values[Modules].load(One)
        class Three(KubedModule):
            def __init__(self, container):
                super().__init__(container)
                container.values[Modules].load(Four)
        class Four(KubedModule):
            def on_load(self): self.container.values[Modules].load(Three)
        """,
    )
    app, _ = make(autoload=False)
    app.load(plug.One)
    assert list(app.modules.loaded) == [plug.One, plug.Two]
    with pytest.raises(Miswired, match=r"(?s)Three .*belongs in on_load"):
        app.load(plug.Three)
    assert list(app.modules.loaded) == [plug.One, plug.Two]


def test_a_module_that_fails_to_load_leaves_nothing(make, written):
    plug = written.load(
        "plug",
        """
        from kubed.core import KubedModule
        from sdk import Extra
        class Plug(KubedModule):
            def on_load(self):
                self.container.provide(Extra, "given")
                raise ValueError("no")
        """,
    )
    app, module = make(autoload=False)
    with pytest.raises(ValueError, match="no") as caught:
        app.load(plug.Plug)
    assert "While loading plug.Plug" in caught.value.__notes__[0]
    assert app.modules.loaded == {}
    assert not app.container.knows(module.Extra)


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("async def on_load(self): ...", "on_load of .* is async"),
        ("def __init__(self, container, client): ...", "the container alone"),
        ("def __init__(self): ...", "the container alone"),
    ],
)
def test_what_can_be_no_module_is_said(make, written, body, why):
    plug = written.load(
        "plug",
        f"from kubed.core import KubedModule\nclass Plug(KubedModule):\n    {body}",
    )
    app, module = make(autoload=False)
    with pytest.raises(Miswired, match=why):
        app.load(plug.Plug)
    with pytest.raises(Miswired, match="Client is no KubedModule"):
        app.load(module.Client)


def test_a_name_that_leads_nowhere(make, tmp_path):
    app, _ = make(autoload=False)
    with pytest.raises(Missing, match="no module 'brokr' is installed"):
        app.load("brokr")
    dist(tmp_path, "bad", GROUP, {"bad": "nothing_there:Plug"})
    app, _ = make(name="again")
    with pytest.raises(BrokenExtension, match=r"'bad' .listed by bad"):
        app.run("idle")
    dist(tmp_path, "second", GROUP, {"broker": "nothing_there:Plug"})
    app, _ = make(name="third", autoload=False)
    with pytest.raises(Miswired, match=r"more than one package .*broker and second"):
        app.load("broker")


def test_whose_a_file_is(written):
    from kubed.core.registry.module import modules_of

    plug = "from kubed.core import KubedModule\nclass {}(KubedModule): ..."
    written.load("one.only", plug.format("Only"))
    written.load("one.deep.file", "")
    written.load("one.sub.module", plug.format("Sub"))
    written.load("one.sub.testing", plug.format("Fake"))
    written.load("two.a", plug.format("A"))
    written.load("two.b", plug.format("B"))
    (written.root / "one" / "bare").mkdir()  # a folder with no __init__.py
    (written.root / "one" / "bare" / "file.py").touch()
    importlib.import_module("one.bare.file")

    def names(file, app=None):
        return [each.__name__ for each in modules_of(file, app)]

    assert names("one.deep.file") == names("one.bare.file") == ["Only"]
    assert names("one.sub.other") == ["Sub"]  # module.py has the package
    assert names("one.sub.testing") == ["Fake"]
    assert names("one.deep.file", app="one") == []  # the app's own is no module's
    assert names("two.a") == ["A"]
    assert names("two.c") == ["A", "B"]  # loading either is enough


async def test_what_belongs_to_no_module_is_there_once_it_is_imported(make, written):
    written.write(
        "helpers",
        "from kubed.core import provide\nfrom sdk import Extra\n"
        "@provide\ndef extra() -> Extra: return 'helped'",
    )
    app, module = make("import helpers", autoload=False)
    assert await app.container.get(module.Extra) == "helped"
    await app.container.aclose()


def test_only_a_modules_methods_make_things(written):
    source = "from kubed.core import provide\nclass Service:\n    @provide\n    def a(self): ..."
    with pytest.raises((TypeError, RuntimeError)) as caught:  # 3.11 wraps it
        written.load("service", source)
    error = caught.value.__cause__ or caught.value
    assert "Service is no KubedModule" in str(error)


async def test_a_method_can_make_something_once_its_class_is_there(written, make):
    app, module = make("""
from kubed.core import provide
class Token:
    @classmethod
    def from_env(cls) -> "Token": return cls()
    @staticmethod
    def spare() -> Extra: return "spare"
provide(Token.from_env)
provide(Token.spare)
""")
    assert isinstance(await app.container.get(module.Token), module.Token)
    assert await app.container.get(module.Extra) == "spare"
    await app.container.aclose()


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (
            "@staticmethod\n    @provide\n    def a() -> int: ...",
            "@provide above @static",
        ),
        ("@provide\n    def a(self): ...", "a of Plug: it has no return type"),
    ],
)
def test_a_method_that_cannot_is_named(written, make, body, why):
    source = f"from kubed.core import KubedModule, provide\nclass Plug(KubedModule):\n    {body}"
    app, _ = make(autoload=False)
    with pytest.raises(TypeError, match=why):
        app.load(written.load("plug", source).Plug)


def test_the_loader_is_a_need(make):
    app, _ = make(autoload=False)
    assert app.container.values[Modules] is app.modules
    assert "purge" not in app.container.names(Command)
    assert issubclass(app.load("broker").__class__, KubedModule)
    assert "purge" in app.container.names(Command)
    assert isinstance(app.container, Container)


def test_a_command_that_its_word_loads_brings_what_is_beside_it(
    written, make, tmp_path, capsys
):
    written.write("ecs", "")
    written.write(
        "ecs.client",
        "from kubed.core import provide\nfrom sdk import Client\n"
        "@provide\ndef client() -> Client: return Client('ecs')",
    )
    written.write(
        "ecs.commands",
        "from sdk import Client\nfrom . import client as _\n"
        "def find(client: Client): return client.url",
    )
    points = {"ecs find": "ecs.commands:find"}
    dist(tmp_path, "ecs", "commands.acme.kubed.io", points)
    app, _ = make(autoload=False)
    assert app.run("ecs", "find") == 0
    assert capsys.readouterr().out == "ecs\n"
