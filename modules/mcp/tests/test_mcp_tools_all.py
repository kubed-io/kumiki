"""A tool that needs all of a type, beside an argument that looks the same."""

from __future__ import annotations

from typing import Annotated

import pytest
from fastmcp import Client, FastMCP
from pydantic import BaseModel, Field

from kubed import mcp
from kubed.core import Container, Label
from kubed.core.registry import registry
from kubed.mcp import put_in

pytestmark = pytest.mark.unit


class Redis: ...


class Card(BaseModel):
    title: str


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


async def test_a_need_is_no_part_of_the_schema_and_an_argument_is():
    @mcp.tool
    async def count(redis: dict[str, Redis], counts: dict[str, int]) -> list[str]:
        return [*redis, *counts]

    @mcp.tool
    async def deck(cards: Annotated[dict[str, Card], Field()]) -> list[str]:
        return [each.title for each in cards.values()]

    box = Container()
    box.provide(Annotated[Redis, Label("jobs")], Redis())
    box.provide(Card, Card(title="of the app"))
    async with Client(put_in(box, FastMCP("t"))) as client:
        tools = {each.name: each for each in await client.list_tools()}
        counted = await client.call_tool("count", {"counts": {"a": 1}})
        dealt = await client.call_tool("deck", {"cards": {"a": {"title": "A"}}})
    assert list(tools["count"].input_schema["properties"]) == ["counts"]
    assert counted.data == ["jobs", "a"]
    assert dealt.data == ["A"]
