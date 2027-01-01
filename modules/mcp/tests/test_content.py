"""Plugins, libraries and delivery on a FastMCP server that no ``QuickMCP`` built."""

from __future__ import annotations

import asyncio
import gc
import subprocess
import sys

import pytest
from fastmcp import Client, FastMCP
from gateway_server import asgi_server
from library_server import Jobs, Notes
from plugin_server import DEMO, listed_by
from skill_server import request

from kubed.core import Container
from kubed.mcp import DeliverySettings
from kubed.mcp.content import add_content
from kubed.mcp.delivery.handshake import META_KEY
from kubed.mcp.serving.shutdown import _Stop

pytestmark = pytest.mark.unit

ENTRY = "skill://t/demo-guide/SKILL.md"


async def test_a_plugin_folder_is_served() -> None:
    server = FastMCP("t")
    add_content(server, Container()).plugins.add(DEMO)
    gc.collect()  # the server alone keeps what it serves
    async with Client(server) as client:
        prompts, agents, uris = await listed_by(client)
        assert (prompts, agents, uris) == (["greet"], ["helper"], [ENTRY])
        read = await client.read_resource(ENTRY)
        assert read[0].text == (DEMO / "skills/demo-guide/SKILL.md").read_text()
        assert (await client.get_prompt("greet", {"who": "Ann"})).messages
        agent = await request(client, "agents/get", name="helper")
        assert agent["agent"] == "helper"


async def test_a_library_is_built_by_the_container_it_was_given() -> None:
    server, container = FastMCP("t"), Container()
    notes = Notes()
    add_content(server, container).libraries.add(notes)
    async with Client(server) as client:
        assert (await client.read_resource("notes://notes/a"))[0].text == "note a"
    assert await container.resolve_outside_call(Notes) is notes


async def test_the_delivery_and_the_instructions_are_the_requests() -> None:
    server = FastMCP("t", instructions="built")
    content = add_content(
        server, Container(), delivery=DeliverySettings(resources="off")
    )
    content.plugins.add(DEMO)
    async with Client(server, mode="legacy") as client:
        result = client.initialize_result
        assert result.instructions == "built"
        assert result.meta[META_KEY]["resources"] == "off"
        tools = {tool.name for tool in await client.list_tools()}
        assert {"list_resources", "read_resource"} <= tools
    content.instructions = lambda resolved: f"resources are {resolved.resources}"
    async with Client(server, mode="legacy") as client:
        assert client.initialize_result.instructions == "resources are off"


async def test_the_servers_own_header_gives_the_gateway_prefix() -> None:
    server = FastMCP("t")
    add_content(server, Container(), header_prefix="Kb").plugins.add(DEMO)
    async with asgi_server(server) as running:
        transport = running.transport(headers={"Kb-Resource-Prefix": "gw+"})
        async with Client(transport) as client:
            read = await client.read_resource(f"gw+{ENTRY}")
    assert str(read[0].uri) == f"gw+{ENTRY}"


def test_a_header_prefix_that_is_no_token_is_refused() -> None:
    with pytest.raises(ValueError, match="is not a header-name token"):
        add_content(FastMCP("t"), Container(), header_prefix="a b")


async def test_a_stop_ends_a_read_that_waits() -> None:
    server, stop, jobs = FastMCP("t"), _Stop(), Jobs()
    add_content(server, Container(), stop=stop).libraries.add(jobs)
    async with Client(server) as client:
        read = asyncio.create_task(client.read_resource("jobs://jobs/a?wait=30"))
        await asyncio.wait_for(jobs.subscribed.wait(), 5)
        stop.event().set()
        answer = await asyncio.wait_for(read, 5)
    assert answer[0].text.startswith("job a working")


def test_it_loads_no_quickmcp() -> None:
    code = (
        "import asyncio, sys\n"
        "from fastmcp import Client, FastMCP\n"
        "from kubed.core import Container\n"
        "from kubed.mcp.content import add_content\n"
        "server = FastMCP('t')\n"
        f"add_content(server, Container()).plugins.add({str(DEMO)!r})\n"
        "async def read():\n"
        "    async with Client(server) as client:\n"
        f"        return await client.read_resource({ENTRY!r})\n"
        "assert asyncio.run(read())\n"
        "assert 'kubed.mcp.app' not in sys.modules"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr


def test_what_its_loggers_quote_is_masked_without_quickmcp() -> None:
    code = (
        "import logging, kubed.mcp.content\n"
        "log = logging.getLogger('kubed.mcp.resources')\n"
        "logging.basicConfig(format='%(message)s')\n"
        "log.warning('reading https://me:hunter2@example.com/x')\n"
    )
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "example.com/x" in ran.stderr and "hunter2" not in ran.stderr
