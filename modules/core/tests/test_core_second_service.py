"""A service on ``pydantic-settings`` in the place of ``kubed-config``'s: the modules and
the app that declare the settings don't know, and nothing of theirs is written again."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import sys
from typing import Any

import pytest
from pydantic import Field, create_model
from pydantic_settings import (
    BaseSettings,
    CliSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)
from test_core_keys import HEAD, make, nothing_set

from kubed.core import App, AppArguments, ConfigService, provide
from kubed.core.settings.declared import coded
from kubed.core.settings.fields import class_in, fields_of

pytestmark = [pytest.mark.unit, pytest.mark.core_alone]


class TheirConfig(ConfigService):
    """An argument, then an env var, then the file, and the code for the rest."""

    def __init__(self, args: AppArguments) -> None:
        self.words = args.words

    def read(self, setting: Any, needs: Any) -> Any:
        name, kind = setting.name, _model_of(setting.said.type, setting.changes)
        words, file = self.words, self.file

        class One(BaseSettings):
            model_config = SettingsConfigDict(
                env_nested_delimiter="_", env_nested_max_split=1, extra="ignore"
            )

            @classmethod
            def settings_customise_sources(cls, settings_cls, **theirs):
                line = CliSettingsSource(
                    settings_cls, cli_parse_args=words, cli_ignore_unknown_args=True
                )
                in_file = YamlConfigSettingsSource(settings_cls, yaml_file=file)
                return line, theirs["env_settings"], in_file

        model = create_model("One", __base__=One, **{name: (kind | None, None)})
        found = model().model_dump(exclude_unset=True)
        if name not in found:
            return coded(setting, needs)
        return coded(setting, needs, found[name], "pydantic-settings")

    @property
    def file(self) -> str | None:
        return "theirs.yaml"


def _model_of(kind: Any, changes: Any) -> Any:
    """A class of settings as a model, whose fields are all unset at first."""
    if (cls := class_in(kind)) is None:
        return kind
    fields = {
        name: (_model_of(said.type, more) | None, Field(None, description=""))
        for name, said, more in fields_of(cls, changes)
    }
    return create_model(cls.__name__, **fields)


SOURCE = """
REGION = setting("region", default="north")
@setting("server")
class Server:
    host: str = setting(default="127.0.0.1")
    port: int = setting(default=80)
    path: str = setting(default="/")
    def __init__(self): self.url = f"http://{self.host}:{self.port}{self.path}"
setting("server.path", default="/app")
@command
def show(region: REGION, server: Server, its: Setting[str]): SEEN.append((region, server, its))
setting("its", default="code")
"""
PLUG = "class Plug(KubedModule): ...\nsetting('late', default=1)\n"


@pytest.fixture
def theirs(make, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("REGION", "ITS", "LATE", "SERVER_HOST", "SERVER_PORT"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "theirs.yaml").write_text(
        "server: {host: file, port: 1}\nregion: file\nlate: 7\n"
    )
    _, module = make(SOURCE, plug=PLUG)

    def theirs(*args: str) -> tuple[App, Any]:
        app = App("acme", file="acme.main", autoload=False, args=args)
        app.load(sys.modules["plug"].Plug)
        app.container.register(ConfigService, _recipe())
        return app, module

    return theirs


def _recipe() -> Any:
    from kubed.core import SINGLETON, Recipe

    return Recipe(TheirConfig, SINGLETON)


def test_it_answers_for_the_same_settings(theirs, monkeypatch):
    app, module = theirs("--server.port", "3")
    assert type(app.config) is TheirConfig
    monkeypatch.setenv("SERVER_PORT", "2")
    monkeypatch.setenv("SERVER_HOST", "env")
    assert app.run("show") == 0
    region, server, its = module.SEEN[0]
    assert server.url == "http://env:3/app"  # an env var, an argument and the code
    assert (region, its.value, its.source) == ("file", "code", "its default")
    assert server is app.config.server is app.config[module.Server]
    assert (app.config["server.port"], app.config.late) == (3, 7)
    assert app.config.file == "theirs.yaml"


def test_each_place_goes_before_the_next(theirs, monkeypatch):
    assert theirs()[0].config.region == "file"
    monkeypatch.setenv("REGION", "env")
    assert theirs()[0].config.region == "env"
    assert theirs("--region", "line")[0].config.region == "line"


def test_its_help_and_its_log_work(theirs, capsys):
    app, _ = theirs()
    assert app.run("show", "--help") == 0
    assert capsys.readouterr().out.startswith("usage: acme show")
