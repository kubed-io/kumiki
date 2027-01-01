"""A key that is declared without its class, and what an edge can tell of an error."""

from __future__ import annotations

import subprocess
import sys

import pytest
from app_ends import again

from kubed.core import SESSION, SINGLETON, App, Container, KubedError, Recipe

pytestmark = pytest.mark.unit

MAIN = """
from typing import Any
from kubed.core import Property, command
from kubed.core.registry import registry
from kubed.core.registry.later import Later, Setting
def load():
    from kubed.core import Config, Field
    class Broker(Config):
        url: str = Field("none", env="BROKER_URL", arg="--broker-url")
    return Broker
IT = Setting("broker.url", str, "BROKER_URL", "--broker-url", "Where it is.", "none")
registry.CLASSIFIERS.append(Later("broker", (IT,), load))
@command
def idle(): ...
@command
def show(broker: Property[Any]): return broker.url
"""


def test_it_is_a_key_like_any_other(written, capsys, monkeypatch):
    written.load("acme.main", MAIN)
    app = App("acme", file="acme.main", version="1")
    assert app.run("show") == 0
    assert again(app).run("show", "--broker-url", "line") == 0
    monkeypatch.setenv("BROKER_URL", "env")
    assert again(app).run("show") == 0
    assert capsys.readouterr().out == "none\nline\nenv\n"
    assert app.run("show", "--help") == 0
    assert "--broker-url TEXT" in capsys.readouterr().out
    assert app.run("schema") == 0
    assert '"broker"' in capsys.readouterr().out


def test_the_apps_own_replaces_it(written, capsys):
    written.load(
        "plug.module",
        MAIN + "from kubed.core import KubedModule\nclass P(KubedModule): ...",
    )
    own = """
        from kubed.core import Config, Field, KubedModule, Property, command, config
        from plug.module import P
        @config("broker")
        class Mine(Config):
            url: str = Field("mine", env="BROKER_URL", arg="--broker-url")
        @command
        def own(broker: Property[Mine]): return broker.url
        """
    module = written.load("acme.main", own)
    app = App("acme", file="acme.main", version="1")
    app.load(module.P)
    assert app.run("own") == 0
    assert capsys.readouterr().out == "mine\n"


def test_who_does_not_ask_for_it_loads_no_pydantic():
    code = f"""{MAIN}
import sys
from kubed.core import App
app = App("a", version="1", autoload=False)
for words in (["idle"], ["--help"]):
    app.run(*words)
assert "pydantic" not in sys.modules
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


class Shared: ...


@pytest.mark.parametrize("kind", [KubedError, ValueError])
async def test_an_error_says_what_was_built_when_that_is_shared(kind):
    def fails():
        raise kind("x")

    container = Container()
    container.provide(str, "bob")
    container.register(Shared, Recipe(fails, SINGLETON))
    with pytest.raises(kind) as failed:
        await container.get(Shared)
    assert failed.value.building == "Shared"

    container.register(Shared, Recipe(fails, SESSION, by=str))
    with pytest.raises(kind) as failed:
        await container.get(Shared)
    assert getattr(failed.value, "building", None) is None
