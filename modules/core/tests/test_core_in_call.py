"""What code that answers a request uses: the needs of a function, and one call."""

from __future__ import annotations

import pytest

from kubed.core import SINGLETON, TRANSIENT, Container, Recipe

pytestmark = pytest.mark.unit


class Hub: ...


class Work: ...


async def test_a_transient_is_one_in_a_call_and_another_in_the_next():
    c = Container()
    c.register(Work, Recipe(Work, TRANSIENT))
    async with c.in_call():
        first = await c.resolve(Work)
        assert await c.resolve(Work) is first
    async with c.in_call():
        assert await c.resolve(Work) is not first


def test_the_needs_are_what_the_container_fills_and_none_is_built():
    c = Container()
    c.register(Hub, Recipe(Hub, SINGLETON))

    def show(name: str, hub: Hub, count: int = 1) -> None: ...

    assert c.needs_of(show) == {"hub": Hub}
    assert not c.built
