"""Fixtures shared by every test."""

from __future__ import annotations

import asyncio
import inspect
from uuid import uuid4

import pytest
from store_fixtures import bounded, engine, engine_name, inbox, store

__all__ = ["bounded", "engine", "engine_name", "inbox", "store"]


@pytest.fixture
async def bus(engine):
    """An entered ``Bus`` under a prefix of its own. Nothing is kept, so nothing is deleted."""
    from kubed.store.bus import Bus

    async with Bus(engine, prefix=f"t{uuid4().hex[:12]}") as entered:
        yield entered


@pytest.fixture
def within():
    async def poll(fn, seconds: float = 5.0):
        deadline = asyncio.get_running_loop().time() + seconds
        while True:
            value = fn()
            if inspect.isawaitable(value):
                value = await value
            if value:
                return value
            if asyncio.get_running_loop().time() >= deadline:
                raise AssertionError(f"not met within {seconds} seconds")
            await asyncio.sleep(0.02)

    return poll


@pytest.fixture
def silent():
    async def check(messages, seconds: float = 0.3):
        """Nothing arrives on ``messages`` within ``seconds``. Use it last: it cancels a read."""
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(anext(messages), seconds)

    return check
