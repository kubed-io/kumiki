"""The schema is a method of ``ConfigService``, and the command of that name calls it."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import json

import pytest
from test_core_keys import PAGE, make, nothing_set

from kubed.core import Command, ConfigService
from kubed.core.errors import Missing

pytestmark = pytest.mark.unit

OWN = """
from kubed.core import ConfigService
from kubed.config.settings.service import KubedConfig
class Mine(KubedConfig):
    def schema(self): return {**super().schema(), "title": "Mine"}
    @command
    def check(self): return "checked"
@provide(symbol=ConfigService)
class Its(Mine): ...
"""


@pytest.fixture
def said(capsys):
    def said(app, *words: str) -> str:
        assert app.run(*words) == 0
        return capsys.readouterr().out.strip()

    return said


def test_it_can_be_called(make, said):
    app, _ = make(PAGE)
    assert app._the_config().schema() == json.loads(said(app, "schema"))
    assert "Prints the JSON Schema of the config file." in said(app, "schema", "--help")


def test_it_is_hooked_moved_and_removed(make, said):
    app, module = make(
        PAGE
        + """
@hook("command:schema:before")
def early(): SEEN.append("before")
@hook("command:schema:after")
def late(): SEEN.append("after")
"""
    )
    said(app, "schema")
    assert module.SEEN == ["before", "after"]
    moved, _ = make("move(Command, 'schema', 'describe')", "moved")
    assert json.loads(said(moved, "describe"))
    gone, _ = make("remove(Command, 'schema')", "gone")
    with pytest.raises(Missing, match="no command 'schema'"):
        gone.run("schema")
    assert gone._the_config().schema()["properties"]


def test_a_command_of_the_apps_own_goes_first(make, said):
    app, _ = make(PAGE + "@command\ndef schema(): return 'mine'")
    assert said(app, "schema") == "mine"


def test_a_service_of_the_apps_own(make, said):
    app, _ = make(PAGE + OWN)
    found = json.loads(said(app, "schema"))
    assert found["title"] == "Mine" and "description" in found["properties"]
    app, _ = make(
        PAGE
        + OWN.split("@provide")[0]
        + "@provide(symbol=ConfigService)\nclass Ours(Mine): ...",
        "other",
    )
    assert json.loads(said(app, "schema"))["title"] == "Mine"
    assert said(app, "check") == "checked"
