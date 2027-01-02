"""``ConfigService`` as an interface: an app with Kumiki's own, with one of its own, and
with one that reads nothing."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from test_core_app_arguments import SOURCE, started
from test_core_keys import HEAD, make, nothing_set

import kubed.config
import kubed.core
from kubed.core import App, ConfigService, Invalid, Setting, setting
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

NEEDS = """
import json
from pathlib import Path
from kubed.core import ConfigService
REGION = setting("region", default="north", doc="Where.")
TOKEN = setting("token", str)
class Poll: every = 5
@setting("server")
class Server:
    host: str = setting(default="127.0.0.1")
    port: int = setting(default=80, ge=1)
    def __init__(self, poll: Poll): self.every = poll.every
    @property
    def url(self): return f"http://{self.host}:{self.port}"
@command
def idle(): SEEN.append("idle")
@command
def values(region: REGION, server: Server): SEEN.append((region, server))
@command
def held(region: Setting[str]): SEEN.append(region)
@command
def secret(token: TOKEN): ...
@command
def flagged(loud: Annotated[bool, Field(arg="--loud")] = False): SEEN.append(loud)
"""
ONE_FILE = """
@provide(symbol=ConfigService)
class OneFile(ConfigService):
    def __init__(self):
        self.all = json.loads(Path("app.json").read_text())

    def get(self, path):
        return self.all[path]
"""
ALL = {"region": "south", "server": {"port": 9}, "server.port": 9}


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("REGION", "SERVER_PORT", "TOKEN", "ACME_CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


# --- One of an app's own ----------------------------------------------------------------


def test_the_apps_own_answers_for_everybody(make, here, monkeypatch):
    (here / "app.json").write_text(json.dumps(ALL))
    monkeypatch.setenv("REGION", "env")  # which this one doesn't look at
    app, module = make(NEEDS + ONE_FILE)
    assert type(app.config) is module.OneFile
    assert app.config is app.container.built[ConfigService]
    assert app.config.get("region") == app.config.region == "south"
    assert app.config["region"] == "south" and app.config["server.port"] == 9
    for each in ("values", "held"):
        assert app.run(each) == 0
    (region, server), its = module.SEEN
    assert (region, type(server)) == ("south", module.Server)
    assert (its.value, its.source, its.default, its.doc) == (
        ("south", "OneFile", "north", "Where.")
    )


def test_a_mapping_that_it_gives_becomes_the_class(make, here):
    """With the defaults in the code for what it lacks, and its constructor."""
    source = """
@setting
class Tls:
    cert: str = setting(default="none")
    strict: bool = setting(default=True)
@setting("site")
class Site:
    name: str = setting()
    tls: Tls = setting()
    def __init__(self): self.shown = f"{self.name} {self.tls.cert}"
setting("site.tls.strict", default=False)
setting("sites", dict[str, Site], default={})
setting("many", list[Site], default=[])
setting("stock", Site, default={"name": "stock", "tls": {"cert": "a"}})
@command
def asks(site: Site, its: Annotated[Setting[Site], Label("site")], many: Setting[list[Site]],
         sites: Setting[dict[str, Site]], stock: Setting[Site], server: Server | None):
    SEEN.append((site, its, many, sites, stock.value, server))
"""
    given = {
        "site": {"name": "one", "tls": {"cert": "x"}},
        "sites": {"a": {"name": "two"}},
        "many": [{"name": "three"}],
        "stock": {"name": "four"},
        "server": {"port": 1},
    }
    (here / "app.json").write_text(json.dumps(given))
    head = "from kubed.core import Label\n"
    app, module = make(head + NEEDS + source + ONE_FILE)
    assert app.run("asks") == 0
    site, its, many, sites, stock, server = module.SEEN[0]
    assert its.value is site and site.shown == "one x" and site.tls.strict is False
    assert [many[0].shown, sites["a"].shown] == ["three none", "two none"]
    assert type(sites["a"].tls) is module.Tls and stock.shown == "four a"
    assert (server.url, server.every) == ("http://127.0.0.1:1", 5)
    whole = module.Server.__new__(module.Server)
    for server, why in [
        ({"prot": 1}, "there is no 'prot' in server: it has host, port"),
        (whole, None),
    ]:
        app, module = make(NEEDS + ONE_FILE, f"acme{id(server)}")
        app.config.all["server"] = server
        if why is None:
            assert app.run("values") == 0 and module.SEEN[0][1] is whole
            continue
        with pytest.raises(Misconfigured, match=why):
            app.run("values")
    app, module = make(head + NEEDS + source + ONE_FILE, "late")
    app.config.all["site"] = {}
    with pytest.raises(
        Misconfigured, match=r"^site\.name isn't set, and has no default"
    ):
        app.run("asks")


def test_what_it_does_not_have(make, here, capsys):
    (here / "app.json").write_text("{}")
    app, module = make(NEEDS + ONE_FILE)
    assert app.run("held") == 0  # which the code says then
    assert (module.SEEN[0].value, module.SEEN[0].source) == ("north", "its default")
    with pytest.raises(Misconfigured, match="token isn't set, and has no default"):
        app.run("secret")
    with pytest.raises(KeyError, match="region"):
        _ = app.config.region
    app.config.parse()
    assert not app.config.unknown and app.config.schema() == {}
    assert app.config.file is None
    with pytest.raises(Miswired, match="OneFile takes no value from code"):
        app.config["region"] = "x"
    with pytest.raises(Invalid, match="doesn't take --region"):
        app.run("idle", "--region", "x")
    capsys.readouterr()
    assert app.run("values", "--help") == 0
    assert "--region" not in capsys.readouterr().out


@pytest.mark.parametrize("how", ["class", "function", "async", "value"])
def test_it_has_the_settings_wherever_it_is_made(make, here, how):
    """Though it says nothing of the container, and calls nobody for that."""
    given = {
        "class": "@provide(symbol=ConfigService)\nclass Own(OneFile): ...",
        "function": "@provide\ndef own() -> ConfigService: return OneFile()",
        "async": "@provide\nasync def own() -> ConfigService: return OneFile()",
        "value": "",
    }[how]
    (here / "app.json").write_text("{}")
    app, module = make(
        NEEDS + ONE_FILE.replace("@provide(symbol=ConfigService)", "") + given
    )
    if how == "value":
        app.container.provide(ConfigService, module.OneFile())
    assert {"region", "server", "token"} <= {*app.config.names()} & {*dir(app.config)}
    app.config.register(setting("more", default=3))
    assert "more" in app.config.names()
    assert not hasattr(app.config, "nope") and getattr(app.config, "x", 3) == 3


def test_an_attribute_that_is_no_setting(make, here):
    """A name that is mistyped in its own ``get`` isn't got from there for ever, and
    neither is one that it has too early."""
    (here / "app.json").write_text('{"extra": 1}')
    app, _ = make(NEEDS + ONE_FILE.replace("self.all[", "self.al["))
    with pytest.raises(AttributeError, match="there is no setting 'al': it has region"):
        app.config.get("region")
    app, _ = make(NEEDS + ONE_FILE.replace("self.all =", "self.al; self.all ="), "two")
    with pytest.raises(AttributeError, match="there is no setting 'al'"):
        _ = app.config
    app, _ = make(NEEDS + ONE_FILE, "three")
    assert app.config["extra"] == app.config.get("extra") == 1  # which nobody declared
    with pytest.raises(AttributeError, match="there is no setting 'extra'"):
        _ = app.config.extra


def test_one_that_waits(make, here):
    source = """
@provide(symbol=ConfigService)
class Waits(ConfigService):
    def get(self, path): raise LookupError(path)
    async def resolve(self, path): return path.upper()
@provide(symbol=Annotated[Setting, Label("late")])
def late() -> str: return "late"
@command
async def asks(config: ConfigService): SEEN.append(await config.resolve("x"))
"""
    app, module = make("from kubed.core import Label\n" + NEEDS + source)
    assert app.run("held") == app.run("asks") == 0
    assert module.SEEN == ["REGION", "X"]


def test_one_that_is_made_in_the_loop(make, here):
    source = """
@provide
async def own() -> ConfigService: return Mine()
class Mine(ConfigService):
    def get(self, path): return "mine"
"""
    app, module = make(NEEDS + source)
    assert app.config.region == "mine"
    assert app.run("held") == 0 and module.SEEN == ["mine"]


def test_a_class_that_imports_nothing_of_the_core(make, here, written):
    written.write(
        "theirs",
        """
class Theirs:
    unknown, file = (), None
    def __init__(self): self.sets = {}
    def get(self, path): return self.sets.get(path, "theirs")
    async def resolve(self, path): return self.get(path)
    def parse_known(self): ...
    def parse(self): ...
    async def validate(self): ...
    def set(self, path, value): self.sets[path] = value
    def register(self, thing): ...
    def names(self): return ["region"]
    def schema(self): return {}
    def take(self, line): ...
    def inputs(self): return ()
    def read(self, setting, needs): return None
    def __getattr__(self, name): return self.get(name)
    def __getitem__(self, path): return self.get(path)
    def __setitem__(self, path, value): self.set(path, value)
""",
    )
    source = "from theirs import Theirs\n@provide\ndef own() -> ConfigService: return Theirs()"
    app, module = make(NEEDS + source)
    assert app.config.region == app.config["region"] == "theirs"
    app.config["region"] = "set"
    assert app.run("held") == app.run("idle", "--help") == 0
    assert module.SEEN == ["set"]


def test_a_fake_in_its_place(make, here):
    class Fake(ConfigService):
        def get(self, path):
            return f"fake {path}"

    app, module = make(NEEDS)
    app.container.provide(ConfigService, Fake())
    assert app.run("held") == 0 and module.SEEN == ["fake region"]
    assert app.config.region == "fake region"


# --- One that reads nothing -----------------------------------------------------------------


def test_each_setting_has_its_coded_default(make, here, monkeypatch, capsys):
    monkeypatch.setenv("REGION", "env")
    source = """
setting("server.port", default=9)
setting("stock", Server, default={"host": "stock"})
setting("steps", list[str], default=["a"])
@provide(symbol=ConfigService)
class Reads(ConfigService): "Nothing."
"""
    app, module = make(NEEDS + source)
    config = app.config
    assert (config.region, config["server.url"]) == ("north", "http://127.0.0.1:9")
    assert app.run("values", "--help") == app.run("values") == 0
    region, server = module.SEEN[0]
    assert region == "north" and server is config.server and server.every == 5
    assert type(config.stock) is module.Server
    assert (config.stock.host, config.stock.port) == ("stock", 80)
    config.steps.append("b")
    other = App("acme", file="acme.main", autoload=False, args=[])
    assert other.config.steps == ["a"]  # the default is as it was for everybody else
    assert {"region", "server", "token"} <= {*config.names()}
    with pytest.raises(Misconfigured, match="token isn't set, and has no default"):
        app.run("secret")
    config.register(setting("more", default=3))
    assert config.more == 3
    with pytest.raises(AttributeError, match="no setting 'nope': it has"):
        _ = config.nope


def test_an_app_with_no_setting_at_all(make, here, capsys):
    app, module = make("@command\ndef idle(): SEEN.append(1)")
    assert app.run("idle") == 0
    assert app.config.names() == [] and not hasattr(app.config, "x")
    app.config.parse()
    assert app.run("idle") == 0 and module.SEEN == [1, 1]
    with pytest.raises(Missing, match="there is no setting 'x'"):
        _ = app.config.x
    with pytest.raises(Missing, match="the setting 'x' is not registered"):
        app.config.get("x")


# --- What is known, and what isn't ------------------------------------------------------------


def test_all_in_one_round(started):
    app = started("--port 9 --tags a")
    app.config.parse()
    assert app.run("show") == 0
    app = started("--prot s3cret --port 9")
    for _ in range(2):
        with pytest.raises(Invalid, match=r"^unknown: --prot$"):
            app.config.parse()
    assert app.config.port == 9


def test_two_rounds_with_modules_between(make, written, here):
    written.write(
        "plug", HEAD + "class Plug(KubedModule): ...\nsetting('late', default=1)"
    )
    source = """
from kubed.core import ConfigService
setting("modules", list[str], default=[])
@command
def setup(config: ConfigService, modules: Modules):
    config.parse_known()
    SEEN.append(config.unknown.args)
    import importlib
    for each in config.modules: modules.load(importlib.import_module(each).Plug)
@command
def runtime(config: ConfigService):
    config.parse_known()
    SEEN.append((config.late, config.unknown.args))
"""
    _, module = make(source)
    line = ["--late", "2", "--modules", "plug", "--oops"]
    app = App("acme", file="acme.main", autoload=False, args=line)
    assert app.config.unknown.args == tuple(line)
    assert app.run("setup") == app.run("runtime") == 0
    assert module.SEEN == [("--late", "2", "--oops"), (2, ("--oops",))]


def test_one_alone_takes_what_is_its_own(started, here):
    (here / "c.yaml").write_text("tags: [a]\nport: 7\nnope: 1\n")
    line = ["--port", "9", "--tags", "b", "--oops"]
    app = started(" ".join(["--config-file", "c.yaml", *line]))

    async def port(config: ConfigService):
        return await config.resolve("port")

    unknown = app.config.unknown
    assert (unknown.args, unknown.file) == (tuple(line), ("tags", "port", "nope"))
    assert app.config.unknown.args == tuple(line)  # to look takes nothing
    assert app._the_runner().run(app.container.call(port)) == 9
    unknown = app.config.unknown
    assert (unknown.args, unknown.file) == (("--tags", "b", "--oops"), ("tags", "nope"))
    assert app.config.get("port") == 9  # the first get sorts out the rest
    unknown = app.config.unknown
    assert (unknown.args, unknown.file) == (("--oops",), ("nope",))


def test_a_wrong_value_is_known_and_stops_only_who_needs_it(started):
    app = started("--port x --tags a")
    app.config.parse()
    assert app.config.tags == ["a"]
    with pytest.raises(Misconfigured, match="--port"):
        _ = app.config.port


def test_one_that_comes_after_the_last_parse(started):
    app = started("--late 2 --port 9 --oops")
    app.config.parse_known()
    assert app.config.unknown.args == ("--late", "2", "--oops")
    app.config.register(setting("late", default=1))
    assert app.config.unknown.args == ("--late", "2", "--oops")
    assert app.config.late == 2
    assert app.config.unknown.args == ("--oops",)


def test_a_word_of_one_alone(started):
    source = SOURCE + "setting('what', default='-', arg=2)"
    app = started("a b --port 9", source)
    assert app.run("idle") == 0
    assert app.config.unknown.args == ("a", "b", "--port", "9")
    assert app._the_runner().run(app.config.resolve("what")) == "b"
    assert app.config.unknown.args == ("a", "--port", "9")


# --- One more setting ---------------------------------------------------------------------------


def test_what_can_be_registered(make, here, monkeypatch):
    monkeypatch.setenv("EXTRA_SIZE", "3")
    app, module = make(NEEDS)
    other = App("acme", file="acme.main", autoload=False, args=[])

    @setting("extra")
    class Extra:
        size: int = setting(default=1)

    @setting
    def many() -> int:
        return 4

    for each in (Extra, many, setting("server.port", default=8), module.REGION):
        app.config.register(each)
        app.config.register(each)
    assert (app.config.extra.size, app.config.many, app.config.server.port) == (3, 4, 8)
    assert type(app.config[Extra]) is Extra and app.config.get(many) == 4
    assert other.config.server.port == 80 and "extra" not in other.config.names()
    with pytest.raises(TooLate, match="'server' was read already, so nothing more"):
        app.config.register(setting("server.host", default="x"))
    other = App("acme", file="acme.main", autoload=False, args=[])
    with pytest.raises(Miswired, match="there is no 'nope' in 'server'"):
        other.config.register(setting("server.nope", default=1))
    assert "nope" not in str(other.config.schema())

    @setting
    class Unnamed:
        size: int = setting(default=1)

    for each in (Unnamed, int, "region", Unnamed.size):
        with pytest.raises(TypeError, match="register takes what setting"):
            app.config.register(each)


# --- What is waited for ---------------------------------------------------------------------------


def test_what_has_to_be_waited_for(make, here, monkeypatch):
    monkeypatch.setenv("VAULT_KEY", "op://v/a")
    source = """
from kubed.core import SecretStr, reference
@setting("vault")
class Vault: key: SecretStr = setting(default="")
@reference("op")
async def op(uri: str) -> str: return "from " + uri
@command
def early(config: ConfigService):
    try: config.get("vault.key")
    except Exception as error: SEEN.append(str(error))
@command
async def fetch(config: ConfigService): SEEN.append(await config.resolve("vault.key"))
@command
def needs(vault: Vault): SEEN.append(vault.key)
"""
    app, module = make(NEEDS + source)
    assert app.run("early") == app.run("fetch") == app.run("needs") == 0
    said, one, other = module.SEEN
    assert "await config.resolve('vault.key') first" in said
    assert one is other is app.config.vault.key
    assert one.get_secret_value() == "from op://v/a"
    late = App("acme", file="acme.main", autoload=False, args=[])
    with pytest.raises(Missing, match=r"await config.resolve\(Vault\) first"):
        late.config.get(module.Vault)


# --- The file ------------------------------------------------------------------------------------


def test_the_file_has_the_apps_name(make, here, monkeypatch):
    for name in ("one", "two", "three"):
        (here / f"{name}.yaml").write_text(f"region: {name}\n")
    monkeypatch.setenv("CONFIG_FILE", "one.yaml")
    _, module = make(NEEDS)

    def app(*args: str, name: str = "acme") -> App:
        return App(name, file="acme.main", autoload=False, args=args)

    def its(app: App) -> tuple[str, str]:
        assert app.run("held") == 0
        return module.SEEN[-1].value, module.SEEN[-1].source

    assert its(app()) == ("one", "the config file (CONFIG_FILE)")
    assert app().config.file == "one.yaml"
    monkeypatch.setenv("ACME_CONFIG_FILE", "two.yaml")
    assert its(app()) == ("two", "the config file (ACME_CONFIG_FILE)")
    assert its(app(name="other"))[0] == "one"
    assert its(app("--config-file", "three.yaml")) == (
        ("three", "the config file (--config-file)")
    )
    monkeypatch.setenv("A_B_CONFIG_FILE", "nowhere.yaml")
    with pytest.raises(
        Misconfigured, match=r"does not exist.*named by A_B_CONFIG_FILE"
    ):
        app(name="a-b").run("held")


# --- Who knows of whom -----------------------------------------------------------------------------

CORE = Path(kubed.core.__file__).parent
CONFIG = Path(kubed.config.__file__).parent


def _imports(folder: Path, name: str) -> dict[str, set[str]]:
    """What each file of the package ``name`` imports, at the top and in a function, but
    for a type checker."""
    found: dict[str, set[str]] = {}
    for file in folder.rglob("*.py"):
        where = file.relative_to(folder)
        if {"tests", "build"} & {*where.parts}:
            continue
        package = [*name.split("."), *where.parent.parts]
        tree = ast.parse(file.read_text())
        for node in tree.body:
            if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
                node.body = []
        its = found[where.as_posix()] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                its |= {each.name for each in node.names}
            if isinstance(node, ast.ImportFrom):
                up = package[: len(package) - node.level + 1] if node.level else []
                base = ".".join([*up, *filter(None, [node.module])])
                its |= {base, *(f"{base}.{each.name}" for each in node.names)}
    return found


def _of(imports: dict[str, set[str]], *names: str) -> dict[str, list[str]]:
    """Which files import something of ``names``."""
    theirs = {f: [e for e in its if e.startswith(names)] for f, its in imports.items()}
    return {file: its for file, its in theirs.items() if its}


def test_the_core_knows_nobody_who_reads_settings():
    found = _of(_imports(CORE, "kubed.core"), "kubed.config")
    assert set(found) == {"resources/connections.py"}  # which is quick-mcp's


def test_the_container_and_the_registry_know_no_setting():
    theirs = ("kubed.core.settings", "kubed.core.interfaces.setting")
    found = _of(_imports(CORE, "kubed.core"), *theirs)
    assert not [e for e in found if e.startswith(("container/", "registry/"))]


def test_kubed_config_is_of_use_without_the_core():
    """Only its module knows that, and what it alone imports."""
    imports = _imports(CONFIG, "kubed.config")
    of_the_core = _of(imports, "kubed.core")
    assert {e for e in of_the_core if not e.startswith("settings/")} == {"module.py"}
    whose = _of(imports, "kubed.config.settings", "kubed.config.module")
    assert {e for e in whose if not e.startswith("settings/")} == {"module.py"}


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        ("logs/urls.py", "masking/urls.py"),
        ("settings/quoted.py", "masking/quoted.py"),
        ("settings/names.py", "plain/names.py"),
    ],
)
def test_what_both_have_is_the_same(ours, theirs):
    """Neither can import the other. Mend one, and copy it."""
    assert (CORE / ours).read_text() == (CONFIG / theirs).read_text()
