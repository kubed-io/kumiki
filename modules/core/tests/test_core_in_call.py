"""What code that answers a request uses: the needs of a function, and one call."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar

import pytest

from kubed.core import SESSION, SINGLETON, TRANSIENT, Container, Recipe
from kubed.core.container import container as module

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


async def test_a_session_does_not_expire_while_a_call_uses_it(monkeypatch):
    now, closed = [0.0], []
    monkeypatch.setattr(module, "monotonic", lambda: now[0])

    @asynccontextmanager
    async def opened():
        yield object()
        closed.append(now[0])

    class Browser: ...

    who = ContextVar("who")
    container = Container()
    container.register(str, Recipe(who.get, TRANSIENT))
    container.register(Browser, Recipe(opened, SESSION, by=str, ttl=10))

    async def another() -> None:
        who.set("other")
        async with container.in_call():
            await container.resolve(Browser)

    who.set("one")
    async with container.in_call():
        mine = await container.resolve(Browser)
        now[0] = 100.0
        await asyncio.create_task(another())
        assert closed == []
        assert await container.resolve(Browser) is mine
    now[0] = 109.0  # the time counts from when the call ended
    await asyncio.create_task(another())
    assert closed == []
    now[0] = 120.0
    await asyncio.create_task(another())
    assert closed == [120.0, 120.0]


async def test_a_task_that_outlives_its_call_keeps_no_session():
    container, go = Container(), asyncio.Event()

    class Browser: ...

    container.provide(str, "one")
    container.register(Browser, Recipe(Browser, SESSION, by=str, ttl=10))

    async def late() -> None:
        await go.wait()
        await container.resolve(Browser)

    async with container.in_call():
        task = asyncio.create_task(late())
    go.set()
    await task
    (session,) = container.sessions.values()
    assert not session.calls


async def test_a_task_that_outlives_its_call_gets_nothing_of_it():
    """What it builds would never be closed, and what is there is closed by now."""
    c, seen = Container(), []

    @asynccontextmanager
    async def opened():
        seen.append("opened")
        yield Work()
        seen.append("closed")

    c.register(Work, Recipe(opened, TRANSIENT))
    c.register(Hub, Recipe(Hub, SINGLETON))
    over = asyncio.Event()

    async def late(own: bool):
        await over.wait()
        await c.resolve(Hub)  # what is shared is there as before
        if not own:
            return await c.resolve(Work)
        async with c.in_call():
            return await c.resolve(Work)

    async with c.in_call():
        await c.resolve(Work)
        tasks = [asyncio.create_task(late(own)) for own in (False, True)]
    over.set()
    refused, given = await asyncio.gather(*tasks, return_exceptions=True)
    assert isinstance(refused, TypeError)
    assert "Work is for one call, and the one that this task was started in" in str(
        refused
    )
    assert isinstance(given, Work)
    assert seen == ["opened", "closed"] * 2
    await c.aclose()
