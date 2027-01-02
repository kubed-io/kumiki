"""An app that nothing reads the config of serves nobody: a token that is set would go
unheard, and the app would be open."""

from __future__ import annotations

import pytest

from kubed.core import App, ConfigService
from kubed.core.errors import Miswired
from kubed.server import Server

pytestmark = [pytest.mark.unit, pytest.mark.core_alone]

SOURCE = """
from kubed.core import ConfigService, command, provide
from kubed.http import api
@api.get("/secret")
def secret() -> str: return "s3cret"
@command
def idle(): ...
"""
OWN = """
@provide(symbol=ConfigService)
class Own(ConfigService): ...            # coded defaults are what this app wants
"""


@pytest.fixture
def app(written, monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", "0123456789abcdef")

    def made(source: str, *modules: str) -> App:
        written.load("acme_unread", source)
        app = App("acme", file="acme_unread", autoload=False, args=[], version="1")
        for each in modules:
            app.load(each)
        return app

    return made


def test_it_refuses_to_serve_and_says_what_is_missing(app):
    made = app(SOURCE, "http")
    assert made.run("idle") == 0
    for command in ("serve", "start"):
        with pytest.raises(Miswired, match=r'AUTH_TOKEN .* app.load\("config"\)'):
            made.run(command)


@pytest.mark.parametrize(
    ("source", "modules"), [(SOURCE, ("http", "config")), (SOURCE + OWN, ("http",))]
)
async def test_with_one_that_reads_or_that_the_app_chose_it_is_there(
    app, source, modules
):
    made = app(source, *modules)
    assert await made.container.get(ConfigService)
    assert await made.container.get(Server, "http")
