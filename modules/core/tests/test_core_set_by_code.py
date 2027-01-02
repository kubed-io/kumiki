"""``ConfigService.set`` and ``register``, ``app.config[...] = ...``, and a place that is
turned off, for an app."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

from typing import Annotated, Any

import pytest
from app_ends import OURS, again
from test_core_keys import HEAD, PAGE, RABBIT, make, nothing_set, value

from kubed.core import App, ConfigService, Label, Setting, setting
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

SOURCE = (
    PAGE
    + """
from dataclasses import dataclass
from pydantic import SecretStr
from kubed.core import ConfigService, each, reference
@setting("server")
@dataclass
class Server:
    host: str = setting(default="127.0.0.1")
    port: int = setting(default=80)
setting("only", str, env=False, arg=False, file=False)
setting("flag", str, default="x", env=False, file=False)
setting("rabbits", dict[str, Server], default={})
setting("token", SecretStr, default=SecretStr(""))
class Connection:
    def __init__(self, server): self.server = server
@provide
def connection(server: Server) -> Connection: return Connection(server)
@command
def show(server: Server, description: Setting[str]): return f"{description} {server.host}:{server.port}"
@command
def need(only: Setting[str], flag: Setting[str]): return f"{only} {flag}"
"""
)


@pytest.fixture
def app(make) -> App:
    return make(SOURCE)[0]


@pytest.fixture
def said(capsys):
    def said(app: App, *words: str) -> str:
        assert app.run(*words) == 0
        return capsys.readouterr().out.strip()

    return said


# --- set ---------------------------------------------------------------------------------


def test_it_goes_before_every_other_place(app, said, monkeypatch, tmp_path):
    (tmp_path / "c.yaml").write_text("server: {host: file, port: 1}\ndescription: file")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    monkeypatch.setenv("SERVER_PORT", "no number")
    app.config["server.port"] = "9"
    app.config["description"] = "code"
    assert said(app, "show", "--description", "flag") == "code file:9"
    assert app.config.server.port == 9


@pytest.mark.parametrize("how", ["before", "command"])
def test_in_a_hook_and_in_a_command(make, said, how):
    source = {
        "before": "@hook('command:show:before')\nasync def early(config: ConfigService): config.set('server', {'port': 9})",
        "command": """
@command
async def outer(config: ConfigService, box: Container):
    config.set("server", Server(host="h", port=9))
    return await (await box.get(Command, "show"))()
""",
    }[how]
    app, _ = make(SOURCE + source)
    words = {"before": "show", "command": "outer"}[how]
    assert said(app, words).endswith(":9")


def test_what_was_read_stays_as_it_is(app):
    assert app.config.server.port == 80
    for path in ("server", "server.port"):
        with pytest.raises(TooLate, match="'server' was read already"):
            app.config[path] = {"port": 1} if path == "server" else 1
    app.config["description"] = "x"  # another key is another matter
    app.config["description"] = "y"  # and so is one that nobody has read
    assert (app.config.server.port, app.config.description) == (80, "y")


def test_one_that_only_code_sets(app, said, monkeypatch, tmp_path):
    (tmp_path / "c.yaml").write_text("only: file\nflag: file\nnope: x")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    monkeypatch.setenv("ONLY", "env")
    monkeypatch.setenv("FLAG", "env")
    for _ in range(2):
        with pytest.raises(
            Misconfigured, match="only code can set it, and has to before"
        ):
            _ = app.config.only
    app.config["only"] = "code"
    assert said(app, "need", "--flag", "line") == "code line"
    assert app.config.unknown.file == ("only", "flag", "nope")
    with pytest.raises(Exception, match="doesn't take --only"):
        again(app).run("need", "--only", "x")


def test_what_is_off_is_not_in_help(app, said):
    shown = said(app, "need", "--help")
    assert " ".join(shown.split()).count("--flag TEXT [default x]") == 1
    assert "only" not in shown.lower().replace("need only", "")


@pytest.mark.parametrize(
    ("path", "value", "kind", "said"),
    [
        ("server.port", "s3cret", Misconfigured, "server.port (code): Input should be"),
        (
            "server.prt",
            1,
            Misconfigured,
            "there is none in server, which has host, port",
        ),
        ("server", 1, Misconfigured, "server (code)"),
        ("token", "op://s3cret", Misconfigured, "can't be a reference"),
        ("nope.a", 1, Missing, "no setting 'nope' to set: the settings are"),
        ("", 1, Missing, "no setting ''"),
        ("descripton", 1, Missing, "Is it 'description'? A new one"),
    ],
)
def test_what_can_not_be_set_says_so_at_once(app, path, value, kind, said):
    before = app.container.names(Setting)
    with pytest.raises(kind) as failed:
        app.config[path] = value
    assert said in str(failed.value) and "s3cret" not in str(failed.value)
    assert app.container.names(Setting) == before
    assert app.config.server.port == 80


def test_by_attribute_it_says_how(app):
    with pytest.raises(AttributeError, match=r'app.config\["only"\] = '):
        app.config.only = "x"


def test_the_settings_of_an_each(make):
    app, module = make(
        SOURCE
        + "@each(Connection)\ndef rabbits(rabbits: Setting[dict[str, Server]]): return rabbits"
    )
    app.config["rabbits"] = {"orders": {"port": 1}, "mail": module.Server(port=2)}

    async def both(box):
        symbol = module.Connection
        return [
            (await box.get(symbol, name)).server.port for name in ("orders", "mail")
        ]

    assert app._the_runner().run(both(app.container)) == [1, 2]
    with pytest.raises(TooLate):
        app.config["rabbits"] = {}


def test_what_wraps_a_key_has_what_code_set(make):
    app, _ = make(
        SOURCE
        + """
@wrap(symbol=Annotated[Setting, Label("description")])
def louder(description: Annotated[Setting[str], Label("description")]): return description.value.upper()
"""
    )
    app.config["description"] = "x"
    assert app.config.description == "X"
    with pytest.raises(TooLate):
        app.config["description"] = "y"


def test_a_key_that_was_moved(make):
    app, _ = make("move(Setting, 'rabbitmq', 'broker')", plug=RABBIT)
    app.config["rabbitmq.url"] = "x"
    app.config["broker.size"] = 1
    assert (app.config.broker.url, app.config.broker.size) == ("x", 1)
    with pytest.raises(TooLate):
        app.config["rabbitmq.url"] = "y"


def test_a_secret_is_masked_before_it_is_read(app, capsys):
    import logging

    from kubed.core.logs import masks

    masks.mask_all(lambda name: None)
    try:
        app.config["token"] = "s3cret-token"
        assert masks.masked("it is s3cret-token") == "it is ***"
        app.run("show")
        assert masks.masked("it is s3cret-token") == "it is ***"
    finally:
        masks.mask_none()


def test_two_apps_have_their_own(app):
    other = again(app)
    app.config["description"] = "one"
    assert (app.config.description, other.config.description) == ("one", "nothing yet")


def test_what_code_had_put_there_as_a_thing(app):
    symbol = Annotated[Setting, Label("description")]
    app.container.provide(symbol, "provided")
    app.config["description"] = "set"
    assert app.config.description == "set"
    other = again(app)
    other.container.provide(symbol, "provided")
    assert other.config.description == "provided"
    with pytest.raises(TooLate):
        other.config["description"] = "late"


def test_the_level_of_the_log(make, capsys, monkeypatch):
    from kubed.core.registry import registry

    monkeypatch.setattr(registry, "CLASSIFIERS", [*registry.CLASSIFIERS, OURS])
    app, _ = make(
        SOURCE
        + """
import logging
@command
def tell(): logging.getLogger("x").info("heard")
@command
def late(config: ConfigService): config.set("logging.level", "DEBUG")
"""
    )
    app.config["logging.level"] = "WARNING"
    app.run("tell")
    assert capsys.readouterr().err == ""
    with pytest.raises(TooLate):  # this run has its log already
        app.run("late")
    app.config["logging.level"] = "INFO"
    app.run("tell")
    assert "heard" in capsys.readouterr().err


# --- A name that nothing declares ----------------------------------------------------------


async def test_a_new_name_is_a_key_that_code_alone_sets(make, monkeypatch, tmp_path):
    (tmp_path / "c.yaml").write_text("greeting: file")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    monkeypatch.setenv("GREETING", "env")
    app, module = make(SOURCE + "def greet(greeting: Setting[str]): return greeting")
    config = await app.container.get(ConfigService)
    config.set("greeting", "hi")
    config.set("greeting", "hello")
    assert "greeting" in config.names()
    assert await config.resolve("greeting") == config.get("greeting") == "hello"
    assert await app.container.call(module.greet) == "hello"
    with pytest.raises(TooLate):
        config.set("greeting", "late")
    assert app.config.greeting == "hello"
    assert await config.resolve("server.port") == 80
    assert config.unknown.file == ("greeting",)


def test_a_key_of_a_module_that_is_not_loaded_is_no_new_one(make, written):
    app, _ = make(SOURCE)
    plug = written.load("plug", HEAD + RABBIT)
    with pytest.raises(Missing, match=r"plug.*rabbitmq.* has it, and isn't loaded"):
        app.config["rabbitmq"] = {}
    app.load(plug.Plug)
    app.config["rabbitmq"] = {"size": 1}
    assert app.config.rabbitmq.size == 1


# --- register ------------------------------------------------------------------------------


def test_a_key_that_one_app_declares_while_it_runs(make, monkeypatch):
    app, _ = make(
        SOURCE
        + """
@hook("command:it:before")
def declare(config: ConfigService):
    config.register(setting("sizes", list[int], default=[1], env="ALL_SIZES"))
@command
def it(box: Container, config: ConfigService): return config.get("sizes")
"""
    )
    other = again(app)
    monkeypatch.setenv("ALL_SIZES", "[2, 3]")
    assert app.run("it") == 0
    assert app.config.sizes == [2, 3]
    assert "sizes" not in other.container.names(Setting)
    with pytest.raises(TooLate, match="'sizes' was read already"):
        app.run("it")


async def test_it_is_as_one_at_the_top_of_a_file(app, monkeypatch):
    config = await app.container.get(ConfigService)
    config.register(setting("region", str, doc="Where.", file=False))
    with pytest.raises(Misconfigured, match=r"region isn't set: REGION or --region"):
        config.get("region")
    assert "region" not in config.schema()["properties"]
    monkeypatch.setenv("REGION", "north")
    assert await app.container.get(Setting[str], "region") == "north"
    with pytest.raises(Exception, match="asks for int"):
        await app.container.get(Setting[int], "region")
    for name, kind in (("path", TypeError), ("help", ValueError), ("a b", ValueError)):
        with pytest.raises(kind):
            config.register(setting(name, str, default=""))


def test_registering_one_that_is_there(app):
    config = app._the_config()
    with pytest.raises(
        Missing, match="the app registers the setting 'description' twice"
    ):
        config.register(setting("description", int, default=1))
    assert app.config.description == "nothing yet"
    with pytest.raises(TooLate, match="so another one can't be registered"):
        config.register(setting("description", int, default=1))


def test_the_apps_goes_before_a_modules(make):
    app, _ = make(SOURCE, plug=RABBIT)
    app.config.register(setting("rabbitmq", str, default="mine"))
    assert app.config.rabbitmq == "mine"


def test_what_was_set_first_is_checked_then(app):
    config = app._the_config()
    config.set("size", "5")
    config.register(setting("size", int, default=1))
    assert app.config.size == 5
    config.set("other", "s3cret")
    with pytest.raises(
        Misconfigured, match=r"other \(code\): Input should be a valid int"
    ):
        config.register(setting("other", int, default=1))
    assert app.config.other == "s3cret"


def test_its_flag_may_be_among_what_the_app_was_started_with(make):
    make(SOURCE)
    app = App("acme", file="acme.main", autoload=False, args=["--region", "north"])
    assert app.config.server.port == 80
    app.config.register(setting("region", str, default=""))
    assert app.config.region == "north"


def test_one_made_in_a_function_is_nowhere_by_itself(app):
    region = setting("region", str, default="north")
    assert "region" not in app.config.names()

    def ask(region):
        return region

    ask.__annotations__ = {"region": region}
    with pytest.raises(Missing, match="there is no setting 'region' here"):
        app._the_runner().run(app.container.call(ask))
    app.config.register(region)
    assert app._the_runner().run(app.container.call(ask)) == "north"


# --- What needs logic of its own -----------------------------------------------------------


def test_a_function_gives_the_value_whatever_the_places_have(
    make, monkeypatch, tmp_path
):
    (tmp_path / "c.yaml").write_text("rabbitmq: {size: [what]}\ndate: {not: a date}")
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    monkeypatch.setenv("RABBITMQ_SIZE", "no number")
    app, _ = make(
        SOURCE
        + """
@provide(symbol=Annotated[Setting, Label("rabbitmq")])
async def mine(server: Server): return {"port": server.port}
@provide(symbol=Annotated[Setting, Label("date")])
def date() -> str: return "today"
@command
def asks(rabbitmq: Setting[dict], date: Setting[str]): return f"{rabbitmq} {date}"
""",
        plug=RABBIT,
    )
    assert app.run("asks") == 0
    assert app.config.rabbitmq == {"port": 80}
    assert app.config["rabbitmq.port"] == 80
    assert app.config.date == app._the_config().get("date") == "today"

    late = again(app)
    with pytest.raises(Miswired, match=r"given whole by acme\.main\.mine"):
        late.config["rabbitmq.size"] = 1
    late.config["rabbitmq"] = "code"
    assert late.config.rabbitmq == "code"


def test_the_first_use_of_the_config_as_a_whole(make):
    app, module = make(
        SOURCE
        + """
@wrap
def first(config: ConfigService) -> ConfigService:
    SEEN.append("first")
    return config
@command
def idle(): ...
@command
def whole(config: ConfigService): ...
"""
    )
    for use in (lambda app: app.config.flag, lambda app: app.run("whole")):
        module.SEEN.clear()
        app = App(
            "acme", file="acme.main", autoload=False, args=["--flag", "x", "--no"]
        )
        assert module.SEEN == []  # and it is made when a flag or a setting is for it
        for _ in range(2):
            use(app)
            _ = app.config.server
        assert module.SEEN == ["first"]
