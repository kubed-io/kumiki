"""``setting`` in each of its forms, and what the container gives for it."""

from __future__ import annotations

import copy
import subprocess
import sys
import typing
from typing import Annotated, Any

import pytest

from kubed.core import App, Label, SecretStr, Setting, setting
from kubed.core.errors import Misconfigured, Missing, Miswired
from kubed.core.settings.definition import Definition

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Annotated, Any, Generic, Literal, TypeVar
from pydantic import SecretStr
from kubed.core import (
    App, ConfigService, KubedModule, Label, Setting, command, each, file, move, provide,
    remove, setting, wrap,
)
"""
MAIN = (
    HEAD
    + """
REGION = setting("region", default="north")

@setting
def entrypoint() -> str:
    "What is run."
    return "serve"

@setting
class Tls:
    cert: str = setting(default="")
    key: SecretStr | None = setting(default=None)
    def __init__(self):
        if bool(self.cert) != bool(self.key):
            raise ValueError("cert and key go together")

@setting("server")
class Server:
    "Where it listens."
    host: str = setting(default="127.0.0.1", doc="The address.")
    port: int = setting(default=8080, env="MY_PORT", ge=1)
    tls: Tls = setting()
    note = "no setting"
    extra: str = "nor is this"

    @property
    def url(self) -> str:
        return f"{'https' if self.tls.cert else 'http'}://{self.host}:{self.port}"
    def bub(self, n: int) -> str: return f"bub {n}"

class Page:
    def __init__(self, server: Server, entrypoint: Setting[str], region: REGION,
                 maybe: REGION | None, many: Annotated[Setting[str], Label("region")]):
        self.server, self.entrypoint = server, entrypoint
        self.region, self.maybe, self.many = region, maybe, many
"""
)


@pytest.fixture
def started(written, monkeypatch):
    """An app whose file has ``source``, started with these words and env vars."""
    for name in ("CONFIG_FILE", "REGION", "ENTRYPOINT", "MY_PORT", "SERVER_HOST"):
        monkeypatch.delenv(name, raising=False)
    there: dict[str, Any] = {}

    def started(source: str = MAIN, *args: str, file: str = "", **env: str):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        if source not in there:
            there[source] = f"acme{len(there)}"
            written.load(f"{there[source]}.main", source)
        if file:
            (written.root / "config.yaml").write_text(file)
            args = (*args, "--config-file", str(written.root / "config.yaml"))
        name = f"{there[source]}.main"
        app = App("acme", file=name, autoload=False, args=args)
        return app, sys.modules[name]

    return started


# --- What is given ---------------------------------------------------------------------


async def test_every_form_and_every_way_to_ask(started):
    app, main = started(
        MAIN, "--region", "south", MY_PORT="9", SERVER_TLS_CERT="c", SERVER_TLS_KEY="k"
    )
    page = await app.container.get(main.Page)
    assert type(page.server) is main.Server and main.Server.__mro__[1:] == (object,)
    assert (page.server.url, page.server.tls.cert) == ("https://127.0.0.1:9", "c")
    assert type(page.region) is str and page.region == page.maybe == "south"
    assert type(page.entrypoint) is Setting and page.entrypoint.value == "serve"
    assert page.many is await app.container.get(Setting, "region")
    assert await app.container.get(main.REGION) == "south"
    assert await app.container.get(main.Server) is page.server


async def test_only_what_says_setting_is_one(started):
    app, main = started(MAIN, NOTE="x", SERVER_NOTE="x", SERVER_EXTRA="x")
    server = await app.container.get(main.Server)
    assert (server.note, server.extra, server.bub(1)) == (
        "no setting",
        "nor is this",
        "bub 1",
    )
    assert "note" not in str(app._the_config().schema()["properties"]["server"])


async def test_in_the_class_it_is_the_definition(started):
    _, main = started()
    assert isinstance(main.Server.port, Definition)
    assert main.Server.port.__supertype__ is int
    assert repr(main.Server.port) == "setting('Server.port')"


def test_a_test_makes_one_by_hand(started):
    _, main = started()
    server = main.Server()
    assert (server.port, server.tls.cert, server.url) == (
        8080,
        "",
        "http://127.0.0.1:8080",
    )
    server.port = 1
    assert (server.port, main.Server().port) == (1, 8080)
    page = main.Page(server, Setting("entrypoint", "x"), "a", None, Setting("b", "b"))
    assert page.entrypoint == "x"


def test_two_apps_of_one_process_share_nothing(started):
    source = HEAD + "@setting('a')\nclass A:\n    many: list[str] = setting(default=[])"
    (one, main), (other, _) = started(source), started(source, "--a-many", "x")
    one.config.a.many.append("y")
    assert (one.config.a.many, other.config.a.many) == (["y"], ["x"])
    assert main.A().many == [] == started(source)[0].config.a.many


# --- The definition is a type --------------------------------------------------------


def test_the_definition_is_read_as_the_type_of_its_value():
    from pydantic import TypeAdapter

    region = setting(default=[])
    region.__set_name__(type("A", (), {"__annotations__": {"x": list[str]}}), "x")
    port = Definition("port", int, {}, sys._getframe())
    assert isinstance(port, typing.NewType) and port.__supertype__ is int

    def page(port: port, maybe: port | None, many: list[port]): ...  # type: ignore

    page.__annotations__ = {"port": port, "maybe": port | None, "many": list[port]}
    hints = typing.get_type_hints(page)
    assert hints["port"] is port and hints["maybe"] == port | None
    assert TypeAdapter(port).validate_python("3") == 3
    assert TypeAdapter(list[port] | None).json_schema()["anyOf"][0]["items"] == {
        "type": "integer"
    }
    assert port(3) == 3 and {port: 1}[port] == 1 and copy.deepcopy(port) is port


def test_fastapi_reads_it_too():
    fastapi = pytest.importorskip("fastapi")
    region = Definition("region", str, {"default": "x"}, sys._getframe())
    app = fastapi.FastAPI()

    def page(region): ...

    page.__annotations__ = {"region": region}
    app.get("/")(page)
    (parameter,) = app.openapi()["paths"]["/"]["get"]["parameters"]
    assert parameter["schema"]["type"] == "string"


# --- Classes of every kind -----------------------------------------------------------


KINDS = {
    "a constructor that needs nothing": """
@setting("x")
class X:
    a: int = setting(default=1)
    def __init__(self): self.b = self.a + 1
""",
    "a constructor with needs": """
class Shelf: ...
@provide
def shelf() -> Shelf: return Shelf()
@setting("x")
class X:
    a: int = setting(default=1)
    def __init__(self, shelf: Shelf, n: int = 1): self.b = self.a + n
""",
    "a dataclass": """
@setting("x")
@dataclass
class X:
    a: int = setting(default=1)
    b: int = field(init=False)
    def __post_init__(self): self.b = self.a + 1
""",
    "a dataclass after": """
@dataclass
@setting("x")
class X:
    a: int = setting(default=1)
    b: int = field(init=False)
    def __post_init__(self): self.b = self.a + 1
""",
    "a frozen one": """
@setting("x")
@dataclass(frozen=True)
class X:
    a: int = setting(default=1)
    @property
    def b(self): return self.a + 1
""",
    "one that extends another": """
@setting
class Base:
    a: int = setting(default=5, env="X_A", ge=1)
    @property
    def b(self): return self.a + 1
@setting("x")
class X(Base):
    a = setting(default=1)
""",
    "generic": """
T = TypeVar("T")
@setting("x")
class X(Generic[T]):
    a: int = setting(default=1)
    @property
    def b(self): return self.a + 1
""",
    "with no types": """
@setting("x")
class X:
    a = setting(default=1)
    def __init__(self): self.b = self.a + 1
""",
}


@pytest.mark.parametrize("kind", KINDS)
def test_a_class_of_any_kind(started, kind):
    source = HEAD + KINDS[kind]
    made = started(source)[0].config.x
    assert (made.a, made.b) == (1, 2)
    app, _ = started(source, "--x-a", "3")
    assert (app.config.x.a, app.config["x.b"]) == (3, 4)
    with pytest.raises(Misconfigured, match=r"x\.a \(arg --x-a\)"):
        started(source, "--x-a", "no")[0].config.x  # noqa: B018


def test_what_a_class_below_says_again(started):
    app, main = started(HEAD + KINDS["one that extends another"], X_A="0")
    with pytest.raises(Misconfigured, match="greater than or equal to 1"):
        app.config.x  # noqa: B018
    assert main.Base.a is not main.X.a and main.Base().a == 5


def test_a_dataclass_by_hand(started):
    _, main = started(HEAD + KINDS["a dataclass"])
    assert (main.X().b, main.X(3).b, main.X(a=4).a) == (2, 4, 4)
    assert main.X(3) == main.X(3) and "a=3" in repr(main.X(3))
    its = started(HEAD + KINDS["a dataclass"])[0]._the_config().schema()
    assert "description" not in its["properties"]["x"]


def test_one_in_itself_and_in_others(started):
    source = (
        HEAD
        + """
@setting
class Node:
    name: str = setting(default="")
    below: list[Node] = setting(default=[])
    one: Node | None = setting(default=None)
@setting
class Step:
    command: str = setting()
    times: int = setting(default=1)
    def __init__(self):
        if self.times < 1: raise ValueError("times has to be 1 or more")
@setting("tree")
class Tree:
    root: Node = setting()
    steps: list[Step] = setting(default=[])
    named: dict[str, Step | None] = setting(default={})
    pair: tuple[int, Step] | None = setting(default=None)
"""
    )
    app, main = started(
        source,
        file="""
tree:
  root: {name: a, below: [{name: b}], one: {name: c}}
  steps: [{command: go}, {command: stay, times: 2}]
  named: {x: {command: x}}
  pair: [1, {command: p}]
""",
    )
    tree = app.config.tree
    assert type(tree.root.below[0]) is type(tree.root.one) is main.Node
    assert [(s.command, s.times) for s in tree.steps] == [("go", 1), ("stay", 2)]
    assert tree.named["x"].command == "x"
    assert type(tree.pair[1]) is main.Step
    assert app.config["tree.steps.1.command"] == "stay"
    assert app.config["tree.root.below.0.name"] == "b"
    for wrong, said in (
        ("{steps: [{command: a, times: 0}]}", r"tree\.steps\.0: times has to be 1"),
        ("{steps: [{}]}", r"tree\.steps\[0\]\.command \(file .*\): it is missing"),
        ("{steps: [{command: a, tims: 0}]}", "Extra inputs are not permitted"),
    ):
        with pytest.raises(Misconfigured, match=said):
            started(source, file=f"tree: {wrong}")[0].config.tree  # noqa: B018


@pytest.mark.parametrize("name", ["value", "name", "file", "copy", "json", "source"])
def test_it_can_have_any_name(started, name):
    source = HEAD + (
        f"setting('{name}', str, default='a')\n@setting('x')\nclass X:\n"
        f"    {name}: str = setting(default='b')\n"
    )
    app, _ = started(source, f"--{name}", "c", f"--x-{name}", "d")
    assert app.config[name] == "c"
    assert app.config[f"x.{name}"] == getattr(app.config.x, name) == "d"
    app, _ = started(source, file=f"{name}: e\nx: {{{name}: f}}")
    assert (app.config[name], app.config[f"x.{name}"]) == ("e", "f")
    assert name in app._the_config().schema()["properties"]["x"]["properties"]


# --- What a mistake is told ----------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("class A:\n    a = setting('a', default=1)", "where a setting has the name"),
        ("setting('a b')", "can't be a setting's name"),
        ("setting('class', str)", "can't be a setting's name"),
        ("setting('_a', str)", "can't be a setting's name"),
        ("setting('path', str)", "its default name would be PATH"),
        ("setting('version', str)", "--version is the app's own"),
        ("setting('a', str, arg='--help')", "--help is the app's own"),
        ("setting('a', str, dflt=1)", "setting takes no dflt="),
        ("setting('a', str, default=1, make=int)", "can only have one"),
        ("setting('a', str, env='')", "no name of an env var"),
        ("setting('a', str, arg=0)", "neither a flag"),
        ("setting('a', str, arg='host')", "neither a flag"),
        ("setting('a', str, file=1)", "file= is True or False"),
        ("setting('a', str, read=1)", "read= is a function"),
        ("@setting\nasync def a() -> str: ...", "is async"),
        ("@setting\ndef a(b) -> str: ...", "takes something"),
        ("@setting('a', env='X')\nclass A: ...", "env= is for one value"),
        ("@setting(env='X')\nclass A: ...", "env= is for one value"),
        ("@setting('a')\nclass A:\n    __slots__ = ()", "has __slots__"),
        (
            "@setting('a')\n@dataclass(slots=True)\nclass A:\n"
            "    a: int = setting(default=1)",
            "slots=True",
        ),
        ("def f():\n    setting('a', str)\nf()", "config.register"),
        (
            "def f():\n    @setting('a')\n    class A: ...\nf()",
            "config.register",
        ),
    ],
)
def test_what_is_told_where_it_is_written(started, source, said):
    with pytest.raises((TypeError, ValueError), match=said):
        started(HEAD + source)


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("@setting('x')\nclass X:\n    a = setting()", "nothing says the type of X.a"),
        ("@setting('x')\nclass X:\n    a: Nope = setting()", "type of X.a can't be"),
        ("@setting\ndef x(): return 1", "nothing says the type"),
        (
            "class In:\n    a: int = setting(default=1)\n"
            "@setting('x')\nclass X:\n    a: In = setting()",
            "put @setting over that class",
        ),
        ("setting('x', App)", "x"),
        ("@setting('x')\nclass X:\n    a: App = setting()", "has a type that none"),
        (
            "@setting('x')\nclass X:\n    a: int = setting(default=1, env='A')\n"
            "    b: int = setting(default=1, env='A')",
            "x.a and x.b both have A",
        ),
    ],
)
def test_what_is_told_once_it_is_asked_for(started, source, said):
    app, _ = started(HEAD + source + "\nsetting('good', default=1)", X="1", X_A="1")
    assert app.config.good == 1
    with pytest.raises((Miswired, Misconfigured), match=said):
        app.config.x  # noqa: B018


async def test_a_class_that_nobody_said_setting_over(started):
    app, main = started(
        HEAD
        + """
class A:
    a: int = setting(default=1)
@setting
class B:
    a: int = setting(default=1)
class NeedsA:
    def __init__(self, a: A): ...
def may(b: B | None): return b
"""
    )
    with pytest.raises(Missing, match=r'NeedsA.*put @setting\("its_name"\) over it'):
        await app.container.get(main.NeedsA)
    with pytest.raises(Missing, match="without a name, for use in others"):
        await app.container.get(main.B)
    assert await app.container.call(main.may) is None


async def test_a_class_under_two_names(started):
    app, main = started(
        HEAD
        + """
@setting
class Station:
    url: str = setting(default="x")
setting("north")(Station)
setting("south")(Station)
def one(station: Annotated[Station, Label("north")]): return station
def alone(station: Station): ...
"""
    )
    north = await app.container.call(main.one)
    assert north is app.config.north is not app.config.south
    assert await app.container.get_all(main.Station) == {
        "north": north,
        "south": app.config.south,
    }
    with pytest.raises(Missing, match="labels are 'north', 'south'"):
        await app.container.call(main.alone)


# --- What replaces, removes and moves it ---------------------------------------------

PLUG = (
    HEAD
    + """
class Plug(KubedModule): ...
LIMIT = setting("limit", int, default=3, env="A_LIMIT", ge=1, doc="How many.")
@setting("box")
class Box:
    size: int = setting(default=1, doc="How big.", le=9)
    lid: str = setting(default="none")
class Shelf:
    def __init__(self, box): self.box = box
@provide
def shelf(box: Box) -> Shelf: return Shelf(box)
"""
)


@pytest.fixture
def plugged(started, written):
    written.load("plug", PLUG)

    def plugged(source: str = "", *args: str, **env: str):
        app, main = started(HEAD + source, *args, **env)
        app.load(sys.modules["plug"].Plug)
        return app, main

    return plugged


async def test_an_app_has_its_own_class_in_the_place_of_a_modules(plugged):
    import plug

    app, main = plugged(
        "from plug import Box\n@setting('box')\nclass Mine(Box):\n"
        "    size = setting(default=5)"
    )
    shelf = await app.container.get(plug.Shelf)
    assert type(shelf.box) is main.Mine and shelf.box.size == 5
    assert await app.container.get(main.Mine) is shelf.box

    app, _ = plugged("@setting('box')\nclass Mine:\n    size: int = setting(default=5)")
    with pytest.raises(Miswired, match="is Mine, and whoever needs Box asks for Box"):
        await app.container.get(plug.Shelf)


def test_an_app_says_one_thing_again_by_its_path(plugged, monkeypatch):
    source = "setting('box.size', default=7, env='HOW_BIG')"
    app, _ = plugged(source)
    assert (app.config.box.size, app.config.box.lid) == (7, "none")
    assert plugged()[0].config.box.size == 1  # which is another app
    its = app._the_config().schema()["properties"]["box"]["properties"]["size"]
    assert (its["default"], its["env"], its["description"]) == (
        7,
        "HOW_BIG",
        "How big.",
    )
    with pytest.raises(Misconfigured, match=r"env HOW_BIG.*less than or equal to 9"):
        plugged(source, HOW_BIG="10")[0].config.box  # noqa: B018
    app.config  # noqa: B018
    with pytest.raises(Misconfigured, match=r"box\.size \(arg --box-size\)"):
        plugged(source, "--box-size", "x")[0].config.box  # noqa: B018


def test_an_app_says_a_value_again(plugged):
    app, _ = plugged("setting('limit', default=5)")
    assert app.config.limit == 5
    assert plugged("setting('limit', default=5)", A_LIMIT="7")[0].config.limit == 7
    with pytest.raises(Misconfigured, match="greater than or equal to 1"):
        plugged("setting('limit', default=5)", A_LIMIT="0")[0].config.limit  # noqa: B018


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("setting('box.sise', default=1)", "no 'sise' in 'box', which has size, lid"),
        ("setting('box.size.x', default=1)", "box.size is one value"),
    ],
)
def test_a_path_that_leads_nowhere(plugged, source, said):
    with pytest.raises(Miswired, match=said):
        plugged(source)[0].config.box  # noqa: B018


def test_a_path_of_no_setting_is_a_warning_and_no_valid_config(plugged, caplog):
    app, _ = plugged("setting('bx.size', default=1)\n@command\ndef go(): ...")
    app.run("go")
    app.run("go")
    assert caplog.text.count("about no setting: there is none called 'bx'") == 1
    with pytest.raises(Misconfigured, match="none called 'bx'"):
        app.run("validate")


async def test_what_is_moved_has_its_new_name_everywhere(plugged):
    import plug

    app, _ = plugged(
        "move(Setting, 'box', 'crate')\nmove(Setting, 'limit', 'most')\n"
        "setting('box.lid', default='oak')",
        "--crate-size",
        "4",
        "--most",
        "8",
        A_LIMIT="1",
    )
    shelf = await app.container.get(plug.Shelf)
    assert (shelf.box.size, shelf.box.lid) == (4, "oak")
    assert shelf.box is app.config.crate
    assert await app.container.get(plug.LIMIT) == 8


async def test_what_is_removed_is_told_by_every_name(plugged):
    import plug

    app, main = plugged(
        "from plug import LIMIT\nremove(Setting, 'box')\nremove(Setting, 'limit')\n"
        "def may(limit: LIMIT | None): return limit"
    )
    with pytest.raises(Missing, match=r"Box is the setting 'box': the app removed it"):
        await app.container.get(plug.Shelf)
    with pytest.raises(Missing, match=r"no setting 'limit' here: the app removed it"):
        await app.container.get(plug.LIMIT)
    assert await app.container.call(main.may) is None


async def test_what_is_not_loaded_is_told(started, written):
    plug = written.load("plug", PLUG)
    app, _ = started(HEAD)
    with pytest.raises(Missing, match=r"and that isn't loaded\. the app asks for it"):
        await app.container.get(plug.Box)
    with pytest.raises(Missing, match="isn't loaded"):
        await app.container.get(plug.LIMIT)


# --- Made and wrapped by a function ---------------------------------------------------


async def test_a_function_gives_one(started):
    app, main = started(
        HEAD
        + """
class Vault: size = 4
@provide
def vault() -> Vault: return Vault()
@provide
def room(vault: Vault) -> Setting[int]: return vault.size
@provide(symbol=Annotated[Setting, Label("other")])
async def more() -> int: return 5
def both(room: Setting[int], other: Setting[int]): return room, other
"""
    )
    room, other = await app.container.call(main.both)
    assert (room, other) == (4, 5) and (room.name, room.source) == ("room", "room")
    assert app.config.room == 4


async def test_a_wrapper_goes_around_what_everybody_has(started):
    app, main = started(
        MAIN
        + """
@wrap
def louder(region: Setting[str]) -> Setting[str]: return region.value.upper()
@wrap(symbol=REGION)
def longer(region: REGION): return region + "!"
@wrap
def other_host(server: Server) -> Server:
    server.host = "example.com"
    return server
""",
        REGION="south",
    )
    region = await app.container.get(Setting, "region")
    assert (region.value, region.source, region.type) == ("SOUTH!", "REGION", str)
    assert await app.container.get(main.REGION) == app.config.region == "SOUTH!"
    assert app.config.server.host == "example.com"
    assert app.config.server is await app.container.get(main.Server)


async def test_what_a_wrapper_says_is_wrong_names_the_setting(started):
    app, _ = started(
        MAIN
        + """
@wrap
def known(region: Setting[str]) -> Setting[str]:
    raise ValueError(f"{region} is nowhere")
@wrap
def checked(server: Server) -> Server:
    raise ValueError("host has to have a dot")
"""
    )
    with pytest.raises(Misconfigured) as failed:
        app.config.region  # noqa: B018
    assert str(failed.value) == (
        "region: north is nowhere. It is set by REGION, --region, or region in the "
        "config file"
    )
    with pytest.raises(Misconfigured, match=r"server\.host is set by SERVER_HOST or"):
        app.config.server  # noqa: B018


def test_many_by_the_class_of_a_module(started):
    app, main = started(
        PLUG
        + """
setting("boxes", dict[str, Box], default={"a": {"size": 2}})
@each(Shelf)
def boxes(boxes: Setting[dict[str, Box]]): return boxes
"""
    )
    get = app.container.get(main.Shelf, "a")
    assert app._the_runner().run(get).box is app.config.boxes["a"]


# --- What it costs -------------------------------------------------------------------


def test_a_secret_loads_no_pydantic_before_there_is_one():
    code = """
import sys
from kubed.core import App, SecretStr, command, setting
@setting("db")
class Db:
    url: str = setting(default="x")
    password: SecretStr | None = setting(default=None)
    token: str = setting(default="", sensitive=True)
@command
def go(db: Db): print(db.url, db.password)
app = App("a", version="1", autoload=False, args=[])
assert app.run("go") == app.run("--help") == 0
assert "pydantic" not in sys.modules
made = SecretStr("x")
import pydantic
assert type(made) is pydantic.SecretStr and isinstance(made, SecretStr)
assert issubclass(pydantic.SecretStr, SecretStr) and not isinstance("x", SecretStr)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("x None\nusage: a")
    assert "--db-password SECRET" in done.stdout


SHAPES: dict[str, Any] = {
    "int": int,
    "switch": bool | None,
    "list": list[str],
    "set": set[int] | None,
    "map": dict[str, int],
    "secret": SecretStr,
    "secrets": list[SecretStr],
    "text": Annotated[str, "x"],
    "either": int | str,
}


def test_what_the_line_is_told_is_what_the_config_reads(started):
    """Who reads the line knows of each setting without pydantic, and it has to be the
    same that is read with it."""
    from kubed.config import Key
    from kubed.core.settings.fields import Said, can_be_set, parts_of
    from kubed.core.settings.model import key_of

    _, main = started()
    said = [Said(kind, {}) for kind in SHAPES.values()]
    said += [
        Said(int, {"default": 1, "env": "N", "file": False}),
        Said(main.Server, {}),
    ]
    for number, each in enumerate(said):
        ours = [p for p in parts_of((f"a{number}",), each, {}) if can_be_set(p)]
        theirs = key_of(f"a{number}", each, {})
        assert isinstance(theirs, Key)
        names = ("path", "env", "arg", "kind", "word", "file", "sensitive", "required")
        for name in names:
            assert [getattr(p, name) for p in ours] == [
                getattr(p, name) for p in theirs.parts
            ], (each, name)
        shown = [(p.default, p.doc or None) for p in ours]
        assert shown == [(p.default, p.doc) for p in theirs.parts]


def test_the_label_of_one():
    assert Annotated[Setting[str], Label("a")].__metadata__ == (Label("a"),)


# --- In the place of the value ---------------------------------------------------------


def test_what_is_put_in_for_the_class_is_what_everybody_has(started):
    app, main = started()
    made = main.Server()
    made.host = "example.com"
    app.container.provide(main.Server, made)
    app.container.provide(main.REGION, "here")
    page = app._the_runner().run(app.container.get(main.Page))
    assert page.server is made is app.config.server is app.config[main.Server]
    assert (page.region, page.many.value, app.config.region) == ("here",) * 3


def test_a_function_that_gives_the_class_has_to_say_the_setting(started):
    app, main = started(MAIN + "@provide\ndef mine() -> Server: return Server()\n")
    with pytest.raises(Miswired, match="which is the setting 'server'"):
        app.config[main.Server]


async def test_a_function_of_the_app_gives_a_modules(plugged):
    import plug

    app, _ = plugged(
        """
from plug import Box
@provide(symbol=Annotated[Setting, Label("box")])
def mine() -> Box:
    made = Box()
    made.size = 8
    return made
"""
    )
    shelf = await app.container.get(plug.Shelf)
    assert shelf.box.size == 8 and shelf.box is app.config.box


@pytest.mark.parametrize("line", ["remove(Server)", "move(Server, None, 'a')"])
def test_it_is_removed_by_its_name(started, line):
    with pytest.raises(TypeError, match="a setting goes by its name"):
        started(MAIN + line)


def test_a_default_that_a_function_makes_is_made_once(started):
    app, main = started(
        HEAD
        + """
MADE = []
@setting
def n() -> int: MADE.append(1); return 3
@setting("x")
class X:
    wait: float = setting(default=3)
    day: str = setting(make=lambda: "monday")
"""
    )
    assert (app.config.n, main.MADE) == (3, [1])
    assert type(app.config.x.wait) is float and app.config.x.day == "monday"


def test_many_threads_make_the_models_of_many_classes(started):
    from concurrent.futures import ThreadPoolExecutor

    names = [f"c{number}" for number in range(12)]
    source = "".join(
        f"@setting\nclass In{n}:\n    a: list[In{n}] = setting(default=[])\n"
        f"@setting('{n}')\nclass C{n}:\n    a: In{n} = setting()\n"
        f"    n: int = setting(default=1)\n"
        for n in names
    )
    app, main = started(HEAD + source, **{f"{n.upper()}_N": "2" for n in names})
    app.config.c0  # noqa: B018
    config = app._the_config()
    with ThreadPoolExecutor(12) as pool:
        found = list(pool.map(config.get_now, names))
    assert [each.n for each in found] == [2] * 12
    assert type(found[3].a) is main.Inc3
