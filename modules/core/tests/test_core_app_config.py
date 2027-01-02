"""``app.config``, and the ``ConfigService`` that it asks."""

from __future__ import annotations

import pytest
from app_ends import end

from kubed.core import App, ConfigService
from kubed.core.errors import Misconfigured, Missing, TooLate

SOURCE = """
from __future__ import annotations
from kubed.core import App, ConfigService, Setting, command, provide, reference, setting

READ, RAN = [], []


@setting
class Step:
    command: str = setting()
    times: int = setting(default=1)


@setting("server")
class ServerConfig:
    host: str = setting(default="127.0.0.1")
    port: int = setting(default=8080)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"


setting("entrypoint", str, default="breakfast")
setting("steps", list[Step], default=[])
setting("stations", dict[str, ServerConfig], default={})
setting("broken", int, default=1)


@reference("op")
async def op(uri: str) -> str:
    READ.append(uri)
    return "from " + uri


@command
async def breakfast(): RAN.append("breakfast")


@command
async def dinner(config: ConfigService, server: ServerConfig):
    RAN.append(("dinner", config.get("server") is server))


@command
def inside():
    RAN.append(APP[0].config.server.port)


@command
async def inside_async():
    RAN.append(APP[0].config.stations)


APP = []
"""


@pytest.fixture
def shop(written, monkeypatch, tmp_path):
    for name in ("CONFIG_FILE", "ENTRYPOINT", "SERVER_PORT", "BROKEN", "STEPS"):
        monkeypatch.delenv(name, raising=False)
    module = written.load("shop.main", SOURCE)
    apps = []

    def made(file: str = "", cls: type[App] = App, **environ: str) -> App:
        for name, value in environ.items():
            monkeypatch.setenv(name, value)
        if file:
            (tmp_path / "shop.yaml").write_text(file)
            monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "shop.yaml"))
        app = cls("shop", file="shop.main", autoload=False)
        apps.append(app)
        module.APP[:] = [app]
        return app

    made.module = module
    yield made
    for app in apps:
        end(app)


def test_it_says_which_command_to_run(shop):
    app = shop(ENTRYPOINT="dinner")
    assert app.run(app.config.entrypoint) == 0
    assert shop.module.RAN == [("dinner", True)]


def test_each_step_of_the_file(shop):
    app = shop("steps: [{command: breakfast, times: 2}, {command: dinner}]")
    for step in app.config.steps:
        for _ in range(step.times):
            app.run(step.command)
    assert shop.module.RAN == ["breakfast", "breakfast", ("dinner", True)]


def test_every_level_by_attribute_and_by_path(shop):
    app = shop(
        "{server: {host: example.com}, stations: {north: {port: 1}}, "
        "steps: [{command: a}]}",
        SERVER_PORT="9",
    )
    config = app.config
    assert config.server.port == config["server.port"] == 9
    assert config["server"] is config.server
    assert config["server.url"] == "http://example.com:9"
    assert config["stations.north.port"] == 1
    assert config["steps.0.command"] == "a"


def test_only_the_key_that_is_asked_for_is_read(shop):
    app = shop(BROKEN="no number")
    assert app.config.server.port == 8080
    with pytest.raises(Misconfigured, match="BROKEN"):
        _ = app.config.broken


@pytest.mark.parametrize(
    ("path", "said"),
    [
        ("server.prot", "no 'prot' in 'server' of the config: it has host, port, url"),
        ("steps.0", "no '0' in 'steps' of the config: it has nothing in it"),
        ("entrypoint.upper", "no 'upper' in 'entrypoint'"),
        ("server.model_dump", "no 'model_dump' in 'server'"),
        ("server.port.real", "no 'real' in 'server.port'"),
        ("", "nothing provides the setting ''"),
    ],
)
def test_what_is_not_there_says_what_is(shop, path, said):
    with pytest.raises(Missing) as error:
        _ = shop().config[path]
    assert said in str(error.value)
    assert error.value.__context__ is None or "loop" not in str(error.value.__context__)


def test_as_any_object_has_it(shop):
    config = shop().config
    assert not hasattr(config, "nope")
    assert getattr(config, "nope", 3) == 3
    assert "entrypoint" in dir(config)
    with pytest.raises(Missing, match="no setting 'nope': it has broken"):
        _ = config.nope


def test_within_a_command_that_is_not_async(shop):
    app = shop(SERVER_PORT="9")
    assert app.run("inside") == 0
    assert app.run("inside-async") == 0
    assert shop.module.RAN == [9, {}]


def test_a_reference_is_there_for_the_main_function_once_it_was_resolved(shop, written):
    source = """
from pydantic import SecretStr
from kubed.core import ConfigService, command, setting
setting("secret", SecretStr, default=SecretStr("x"))
@command
async def fetch(config: ConfigService): await config.resolve("secret")
"""
    written.load("shop.more", source)
    app = shop(SECRET="op://v/a")
    with pytest.raises(Missing, match=r"await config.resolve\('secret'\) first"):
        _ = app.config.secret
    assert app.run("fetch") == 0
    assert app.config.secret.get_secret_value() == "from op://v/a"
    assert app.config.secret is app.config.secret
    assert shop.module.READ == ["op://v/a"]


def test_a_flag_of_the_same_line_is_an_error_once_the_key_was_read(shop):
    app = shop()
    assert app.config.server.port == 8080
    with pytest.raises(TooLate, match="--server-port can't set it now"):
        app.run("breakfast", "--server-port", "9")


def test_a_flag_counts_for_the_command_that_it_is_given_to(shop):
    app = shop(ENTRYPOINT="dinner")
    assert app.run(app.config.entrypoint, "--server-port", "9") == 0
    assert app.config.server.port == 9  # as the command has read it

    app = shop(ENTRYPOINT="breakfast")
    assert app.run(app.config.entrypoint, "--server-port", "9") == 0
    assert app.config.server.port == 8080  # which nobody had read, and the line is over


def test_it_loads_the_modules_once(shop, monkeypatch):
    app = shop()
    app.autoload, loads = True, []
    monkeypatch.setattr(app.modules, "load_all", lambda: loads.append(1))
    _ = app.config.server, app.config.entrypoint
    assert loads == [1]


def test_an_app_can_have_a_service_of_its_own(shop, written):
    written.load(
        "shop.own",
        """
        from kubed.core import ConfigService, provide

        class Mine(ConfigService):
            def get(self, path):
                return "mine " + path

        @provide
        def own() -> ConfigService:
            return Mine()
        """,
    )
    assert shop().config.entrypoint == "mine entrypoint"


async def test_the_service_lists_and_reads_none(shop):
    app = shop(BROKEN="no number")
    service = await app.container.get(ConfigService)
    assert "server" in service.names()
    assert not [s for s in app.container.built if "Setting" in str(s)]
    assert await service.resolve("server.port") == service.get("server.port") == 8080
