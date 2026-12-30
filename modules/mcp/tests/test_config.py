"""A server's config: its sections over the built-in ones, and what it injects."""

from __future__ import annotations

import argparse
import dataclasses
import types

import pytest
from fastmcp import Client
from pydantic import ValidationError

import kubed.config
import kubed.mcp.settings.config
from kubed.config import Config, Field, config
from kubed.mcp import Inject, QuickMCP
from kubed.mcp.settings.config import _compose, config_schema

pytestmark = pytest.mark.unit


# -- the built-in sections


@config()
class Root(Config):
    name: str = "flow"

    @property
    def shout(self) -> str:
        return self.name.upper()


@config("recording")
class Recording(Config):
    inbox: str | None = Field(
        None, doc="Where recordings go", env="RECORDING_INBOX", arg="--recording-inbox"
    )

    @property
    def enabled(self) -> bool:
        return self.inbox is not None


@config("base")
class Base(Config):
    a: int = 1


@config("base")
class Sub(Base):
    b: int = 2


def test_a_servers_subclass_replaces_a_built_in(monkeypatch) -> None:
    monkeypatch.setattr(kubed.mcp.settings.config, "_builtin_sections", lambda: (Base,))
    composed = _compose([[Sub]])
    assert composed.held["base"] is Sub
    assert composed.replaced["base"] == (Base,)


class Unregistered(Config):
    token: str = "hunter2"


@dataclasses.dataclass
class Settings:
    port: int = 8000


def test_the_schema_includes_the_built_ins(monkeypatch) -> None:
    monkeypatch.setattr(kubed.mcp.settings.config, "_builtin_sections", lambda: (Base,))
    assert "base" in config_schema()["properties"]


# -- a server's config


def test_the_config_is_there_right_after_construction_and_frozen() -> None:
    mcp = QuickMCP("t", sections=[Root, Recording], config={"name": "kb"})
    assert mcp.config.name == "kb"
    with pytest.raises(ValidationError):
        mcp.config.name = "other"
    with pytest.raises(AttributeError):
        mcp.config = None  # no setter


def test_a_server_with_no_sections_has_only_the_built_ins() -> None:
    assert set(type(QuickMCP("t", environ={}).config).model_fields) == {
        "transport",
        "server",
        "telemetry",
        "delivery",
        "logging",
        "redis",
        "store",
    }


def test_a_bad_config_stops_construction() -> None:
    with pytest.raises(ValueError, match=r"recording\.nope \(code\)"):
        QuickMCP("t", sections=[Recording], config={"recording": {"nope": 1}})


async def test_sections_and_the_config_are_injected_by_class() -> None:
    mcp = QuickMCP("t", sections=[Root, Base, Sub], environ={})

    @mcp.tool
    def seen(
        sub: Inject[Sub], base: Inject[Base], whole: Inject[Config], root: Inject[Root]
    ) -> dict:
        return {"sub": sub is base, "whole": whole is root is mcp.config, "b": base.b}

    async with Client(mcp.server) as client:
        assert (await client.call_tool("seen", {})).data == {
            "sub": True,
            "whole": True,
            "b": 2,
        }


def test_the_composed_class_is_not_a_key() -> None:
    # The composed class isn't a key: Root and Config resolve, it doesn't.
    mcp = QuickMCP("t", sections=[Root], environ={})
    assert mcp._container.knows(Root) and mcp._container.knows(Config)
    assert not mcp._container.knows(type(mcp.config))


def test_sections_must_be_an_iterable() -> None:
    with pytest.raises(
        TypeError, match=r"sections= takes an iterable of section classes"
    ):
        QuickMCP("t", sections=5, environ={})  # type: ignore[arg-type]
    with pytest.raises(TypeError, match=r"sections= takes an iterable"):
        _compose([None])  # type: ignore[list-item]


@pytest.mark.parametrize(
    "values, match",
    [
        (Settings(), "sections="),
        (argparse.Namespace(port=1), "sections="),
        (types.SimpleNamespace(delivery=None), "sections="),
        (Unregistered(), "sections="),
        ([Recording], "sections="),
    ],
)
def test_old_call_shapes_are_type_errors_through_the_server(values, match) -> None:
    with pytest.raises(TypeError, match=match):
        QuickMCP("t", sections=[Root, Recording], config=values)


def test_an_instance_in_sections_is_a_type_error_through_the_server() -> None:
    with pytest.raises(
        TypeError, match="Sections are classes, got an instance of Root"
    ):
        QuickMCP("t", sections=[Root()], environ={})


# -- the public names


@pytest.mark.parametrize(
    "name", ["Config", "ConfigError", "Field", "NoDecode", "Source", "config"]
)
def test_the_public_names_are_the_modules_own(name) -> None:
    assert getattr(kubed.mcp, name) is getattr(kubed.config, name)
