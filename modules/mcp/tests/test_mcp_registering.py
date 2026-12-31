"""What ``kubed.core`` registers, reached from a tool's parameter."""

from __future__ import annotations

from typing import Annotated

import pytest
from fastmcp import Client

from kubed.core import Label
from kubed.mcp import Inject, QuickMCP

pytestmark = pytest.mark.unit


class Redis:
    def __init__(self, of: str) -> None:
        self.of = of


Cache = Annotated[Redis, Label("cache")]


async def test_a_tool_takes_one_by_its_label() -> None:
    mcp = QuickMCP("t", environ={})
    mcp.singleton(Redis, instance=Redis("default"))
    mcp.singleton(Cache, lambda: Redis("cache"))

    @mcp.server.tool
    async def of(redis: Inject[Redis], cache: Inject[Cache]) -> list[str]:
        return [redis.of, cache.of]

    async with Client(mcp.server) as client:
        assert (await client.call_tool("of", {})).data == ["default", "cache"]
        assert not (await client.list_tools())[0].input_schema.get("properties")
