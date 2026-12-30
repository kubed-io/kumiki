"""What the server tells an agent that connects to it."""

from __future__ import annotations

import re

from fastmcp import Client

from kubed.devtools.app import build
from kubed.mcp import load_config


async def test_the_instructions_name_skills_the_server_serves():
    mcp = build(load_config(config={}))
    async with Client(mcp.server, mode="legacy") as client:
        instructions = client.initialize_result.instructions or ""
        named = re.findall(r"skill://\S+\.md", instructions)
        assert named, "the instructions name no skill"
        for uri in named:
            assert await client.read_resource(uri)
