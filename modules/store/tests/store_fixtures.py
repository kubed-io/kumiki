"""The engine fixtures that store's and mcp's tests both use."""

from __future__ import annotations

import asyncio
import os
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import pytest


def _redis_parts(url: str) -> dict[str, Any]:
    """``RedisSettings``' parts from a ``redis://`` or ``rediss://`` URL."""
    split = urlsplit(url)
    path = split.path.lstrip("/")
    parts: dict[str, Any] = {
        "host": split.hostname or "localhost",
        "port": split.port or 6379,
        "db": int(path) if path else 0,
    }
    if split.username:
        parts["username"] = unquote(split.username)
    if split.password is not None:
        parts["password"] = unquote(split.password)
    if split.scheme == "rediss":
        parts["ssl"] = True
    return parts


@pytest.fixture(params=["memory", "redis"])
def engine_name(request) -> str:
    """The store engine a test runs on: ``memory``, and ``redis`` on the Redis that
    ``STORE_TEST_REDIS_URL`` names, which skips its leg when it is unset."""
    if request.param == "redis" and not os.environ.get("STORE_TEST_REDIS_URL"):
        pytest.skip("STORE_TEST_REDIS_URL is not set")
    return request.param


@pytest.fixture
async def engine(engine_name):
    """The ``Engine`` a test runs on: a ``MemoryEngine``, or a ``RedisEngine`` whose
    ``Redis`` is closed after the test."""
    from kubed.store.connection import Redis, RedisSettings
    from kubed.store.engines import MemoryEngine, RedisEngine

    if engine_name == "memory":
        yield MemoryEngine()
        return
    redis = Redis(RedisSettings(**_redis_parts(os.environ["STORE_TEST_REDIS_URL"])))
    try:
        yield RedisEngine(redis)
    finally:
        await redis.aclose()


@pytest.fixture
async def store(engine):
    """An entered ``Store`` under a prefix of its own, its keys deleted after the test."""
    from kubed.store.values import Store

    prefix = f"t{uuid4().hex[:12]}"
    async with Store(engine, prefix=prefix) as entered:
        yield entered
        client = await entered._conn()
        keys = [key async for key in client.scan_iter(match=f"{prefix}:*")]
        if keys:
            await client.delete(*keys)


@pytest.fixture
async def inbox(engine):
    """An ``Inbox`` under a prefix of its own, its keys deleted after the test."""
    from kubed.store.inbox import Inbox

    prefix = f"t{uuid4().hex[:12]}"
    yield Inbox(engine, prefix=prefix)
    client = await engine.client()
    keys = [key async for key in client.scan_iter(match=f"{prefix}:*")]
    if keys:
        await client.delete(*keys)


@pytest.fixture
def bounded():
    async def run(awaitable, seconds: float = 5.0):
        return await asyncio.wait_for(awaitable, seconds)

    return run
