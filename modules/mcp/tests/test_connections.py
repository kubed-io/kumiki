"""Connections on a ``QuickMCP``: what it injects and serves, the load's ``env://``
and ``file://``, and its own wording (CON-4, CON-8)."""

from __future__ import annotations

import os

import pytest
from fastmcp import Client

from kubed.mcp import (
    ConfigError,
    Connections,
    Inject,
    QuickMCP,
    load_config,
)

pytestmark = pytest.mark.unit


def server() -> QuickMCP:
    return QuickMCP("t", config={})


def test_a_refusal_names_kubed_mcp():
    with pytest.raises(ValueError) as caught:
        server().add_connection("env://", settings=None)
    assert str(caught.value) == (
        "env://: env:// and file:// are kubed-mcp's own connections"
    )


async def test_connections_is_injectable():
    mcp = server()

    @mcp.tool
    def same(connections: Inject[Connections]) -> bool:
        return connections is mcp.connections

    async with Client(mcp.server) as client:
        assert (await client.call_tool("same", {})).data is True


async def _served(mcp: QuickMCP) -> tuple[list[str], list[str], list[str]]:
    async with Client(mcp.server) as client:
        return (
            sorted(t.name for t in await client.list_tools()),
            sorted(str(r.uri) for r in await client.list_resources()),
            sorted(t.uri_template for t in await client.list_resource_templates()),
        )


async def test_a_connection_serves_nothing():
    bare = await _served(server())
    mcp = server()
    added = mcp.add_connection("op://", settings={"token": "MARK"})
    mcp.add_connection("https://flows.example.com/", settings="f")
    assert await _served(mcp) == bare
    assert "MARK" not in repr(added)  # nor its repr, which a provider may log


def test_env_and_file_read_the_load(tmp_path, monkeypatch):
    (tmp_path / "rel").write_text("  from the file\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("A", raising=False)
    mcp = QuickMCP("t", loaded=load_config(environ={"A": "a "}))
    monkeypatch.chdir(os.sep)
    read = mcp.connections.read
    assert read("env://A", rule=None) == "a "
    assert read("file://rel", rule=None) == "from the file"
    with pytest.raises(ConfigError) as caught:
        read("env://B", rule=None)
    assert str(caught.value) == "env://B: no env var B"
