"""What ``kubed.core`` registers, reached from a tool's parameter."""

from __future__ import annotations

from typing import Annotated

import pytest
from fastmcp import Client

from kubed.core import Label
from kubed.mcp import Inject, QuickMCP

pytestmark = pytest.mark.unit


class Lost: ...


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


async def test_a_tool_takes_one_that_may_be_none() -> None:
    mcp = QuickMCP("t", environ={})
    mcp.singleton(Redis, instance=Redis("default"))

    @mcp.server.tool
    async def of(redis: Inject[Redis | None], lost: Inject[Lost | None]) -> list[str]:
        return [redis.of, str(lost)]

    async with Client(mcp.server) as client:
        assert (await client.call_tool("of", {})).data == ["default", "None"]


async def test_a_factory_takes_a_class_that_nobody_registered() -> None:
    mcp = QuickMCP("t", environ={})

    def redis(lost: Lost) -> Redis:
        return Redis(type(lost).__name__)

    mcp.singleton(Redis, redis)
    assert (await mcp.resolve(Redis)).of == "Lost"


async def test_a_tool_takes_what_is_wrapped(written) -> None:
    acme = written.load(
        "acme_plug",
        """
        from kubed.core import provide, wrap

        class Client:
            def __init__(self, of): self.of = of

        @provide
        def client() -> Client: return Client("plug")

        @wrap
        def traced(client: Client) -> Client: return Client(f"traced {client.of}")
        """,
    )
    mcp = QuickMCP("t", environ={})

    async def of(client) -> str:
        return client.of

    of.__annotations__["client"] = Inject[acme.Client]
    mcp.server.tool(of)

    async with Client(mcp.server) as client:
        assert (await client.call_tool("of", {})).data == "traced plug"
