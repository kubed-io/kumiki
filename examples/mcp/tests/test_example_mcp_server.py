"""The MCP example, driven by a real client: over stdio, then over HTTP."""

import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp_tasks.client import call_tool_task

from kubed.mcp.resources import libraries_group

SERVER = str(Path(sys.executable).parent / "kubed-example-mcp")


@pytest.fixture
def stdio():
    return Client(StdioTransport(SERVER, [], env=dict(os.environ)))


@pytest.fixture
def url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([SERVER, "--transport", "http", "--port", str(port)])
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            assert server.poll() is None and time.monotonic() < deadline
            try:
                if httpx2.get(f"{base}/started").status_code == 200:
                    break
            except httpx2.TransportError:
                time.sleep(0.05)
        yield f"{base}/mcp"
    finally:
        server.terminate()
        server.wait(timeout=10)


async def test_greet_uses_the_greeter_an_entry_point_names(stdio):
    async with stdio as client:
        polite = await client.call_tool("greet", {"name": "Ada"})
        loud = await client.call_tool("greet", {"name": "Ada", "style": "shouty"})

    assert polite.data == "Good day, Ada."
    assert loud.data == "HELLO ADA!"


async def test_the_plugin_is_served(stdio):
    async with stdio as client:
        prompt = await client.get_prompt("greet", {"name": "Ada"})
        reads = [
            await client.read_resource(uri)
            for uri in (
                "skill://hello-world/hello/SKILL.md",
                "agent://hello-world/greeter.md",
                "rule://hello-world/politeness.md",
            )
        ]

    assert "Greet Ada" in prompt.messages[0].content.text
    skill, agent, rule = (read[0].text for read in reads)
    assert "Say hello" in skill
    assert "You greet people" in agent
    assert "Always say please" in rule


async def test_the_library_serves_jokes(stdio):
    async with stdio as client:
        index = await client.read_resource("joke://jokes/_index.md")
        joke = await client.read_resource("joke://jokes/bee")

    assert "joke://jokes/bee" in index[0].text
    assert "honeycomb" in joke[0].text


async def test_the_store_counts(stdio):
    async with stdio as client:
        await client.call_tool("count", {"thing": "sheep"})
        second = await client.call_tool("count", {"thing": "sheep"})

    assert second.data == 2


async def test_the_inbox_forgets_a_note_once_read(stdio):
    async with stdio as client:
        await client.call_tool("leave_note", {"to": "bob", "text": "buy milk"})
        first = await client.call_tool("read_notes", {"me": "bob"})
        second = await client.call_tool("read_notes", {"me": "bob"})

    assert first.data == ["buy milk"]
    assert second.data == []


async def test_the_bus_echoes_a_shout(stdio):
    async with stdio as client:
        heard = await client.call_tool("shout", {"text": "hello"})

    assert heard.data == "HELLO"


async def test_a_nap_runs_as_a_task(stdio):
    async with stdio as client:
        # raises unless the server takes the call as a task
        task = await call_tool_task(client, "nap", {"dream": "cheese"})
        result = await task.result()
    assert result.data == "Woke up after dreaming of cheese."


async def test_a_client_over_http_that_only_calls_tools(url):
    async with Client(f"{url}?resources=off") as client:
        names = [tool.name for tool in await client.list_tools()]
        read = await client.call_tool(
            "read_resource", {"uri": "skill://hello-world/hello/SKILL.md"}
        )

    assert {"list_resources", "read_resource"} <= set(names)
    assert "Say hello" in read.content[0].text


@pytest.mark.xfail(
    strict=True,
    reason="a hyphenated server name makes an entry-point group no package can declare",
)
def test_a_library_of_this_server_can_be_installed():
    group = libraries_group("hello-world")

    assert re.fullmatch(r"\w+(\.\w+)*", group.name)
