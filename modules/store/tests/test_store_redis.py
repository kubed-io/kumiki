"""``RedisSettings``' URL and ``Redis``' clients."""

from __future__ import annotations

import asyncio
import threading
from unittest import mock

import pytest

from kubed.store.connection import Redis, RedisSettings

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("kwargs", "url"),
    [
        ({"host": "h", "port": 1, "db": 2}, "redis://h:1/2"),
        ({"password": "pw"}, "redis://:pw@h:1/0"),
        ({"username": "u"}, "redis://u@h:1/0"),
        ({"username": "u", "password": "pw"}, "redis://u:pw@h:1/0"),
        ({"username": "u", "password": "pw", "ssl": True}, "rediss://u:pw@h:1/0"),
    ],
)
def test_the_url_is_assembled(kwargs, url):
    base = {"host": "h", "port": 1, "db": 0} | kwargs
    settings = RedisSettings(**base)
    assert type(settings.url).__name__ == "SecretStr"
    assert settings.url.get_secret_value() == url
    if "password" in kwargs:
        assert "pw" not in repr(settings)
    assert "redis://" not in repr(settings)


async def test_a_password_with_reserved_characters_reaches_the_client_raw_and_the_url_escaped():
    settings = RedisSettings(host="h", port=1, username="u@x", password="p/w:@%")
    assert settings.url.get_secret_value() == "redis://u%40x:p%2Fw%3A%40%25@h:1/0"
    client = await Redis(settings).client()
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["password"] == "p/w:@%"
    assert kwargs["username"] == "u@x"


async def test_the_client_is_built_from_the_parts():
    from redis.asyncio.connection import SSLConnection

    settings = RedisSettings(host="h", port=1, db=2, username="u", password="pw")
    pool = (await Redis(settings).client()).connection_pool
    kwargs = pool.connection_kwargs
    assert (kwargs["host"], kwargs["port"], kwargs["db"]) == ("h", 1, 2)
    assert (kwargs["username"], kwargs["password"]) == ("u", "pw")
    assert pool.connection_class is not SSLConnection
    secure = Redis(RedisSettings(ssl=True))
    assert (await secure.client()).connection_pool.connection_class is SSLConnection


async def test_a_client_is_kept_for_its_loop_and_dropped_when_the_loop_closes():
    r = Redis(RedisSettings(host="127.0.0.1", port=1))
    first = await r.client()
    assert await r.client() is first
    seen: list = []

    def other() -> None:
        async def run() -> None:
            seen.append(await r.client())

        asyncio.run(run())

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    assert seen[0] is not first
    assert await r.client() is first
    # the closed loop's entry was dropped on that access
    assert len(r._loops) == 1
    await r.aclose()


async def test_the_subscriber_has_a_pool_of_its_own():
    r = Redis(RedisSettings())
    sub = await r.subscriber()
    assert sub.connection_pool is not (await r.client()).connection_pool
    assert await r.subscriber() is sub


def test_the_sync_client_is_one_per_process():
    import redis

    r = Redis(RedisSettings())
    client = r.sync_client()
    assert isinstance(client, redis.Redis)
    assert r.sync_client() is client
    seen: list = []
    thread = threading.Thread(target=lambda: seen.append(r.sync_client()))
    thread.start()
    thread.join()
    assert seen == [client]


async def test_closing_closes_every_client_and_the_next_use_builds_again():
    import redis.asyncio

    made: list = []

    def spy(**kwargs):
        client = mock.AsyncMock()
        made.append(client)
        return client

    with mock.patch.object(redis.asyncio, "Redis", side_effect=spy):
        async with Redis(RedisSettings()) as r:
            await r.client()
            await r.subscriber()
        assert len(made) == 2
        for client in made:
            client.aclose.assert_awaited_once()
        await r.client()
        assert len(made) == 3


# -- against a real server: skipped unless STORE_TEST_REDIS_URL names one


@pytest.fixture
def live() -> RedisSettings:
    import os
    from urllib.parse import urlparse

    url = os.environ.get("STORE_TEST_REDIS_URL")
    if not url or not url.startswith("redis://"):
        pytest.skip("STORE_TEST_REDIS_URL is not set")
    parsed = urlparse(url)
    return RedisSettings(
        host=parsed.hostname or "localhost",
        port=parsed.port or 6379,
        db=int(parsed.path.lstrip("/") or 0),
    )


async def test_a_live_client_round_trips_and_the_subscriber_has_its_own_pool(live):
    from uuid import uuid4

    key = f"t{uuid4().hex[:12]}:redis-resource"
    async with Redis(live) as r:
        client, sub = await r.client(), await r.subscriber()
        try:
            await client.set(key, "v")
            assert await sub.get(key) == b"v"
            assert sub.connection_pool is not client.connection_pool
        finally:
            await client.delete(key)


async def test_a_live_sync_client_works_from_a_thread(live):
    from uuid import uuid4

    key = f"t{uuid4().hex[:12]}:redis-resource-sync"
    r = Redis(live)
    seen: list = []

    def use() -> None:
        client = r.sync_client()
        client.set(key, "v")
        seen.append(client.get(key))
        client.delete(key)

    thread = threading.Thread(target=use)
    thread.start()
    thread.join()
    assert seen == [b"v"]
    await r.aclose()


async def test_an_unreachable_server_fails_on_use_not_on_build():
    r = Redis(RedisSettings(host="127.0.0.1", port=1))
    client = await r.client()
    with pytest.raises(Exception, match=r"127\.0\.0\.1"):
        await client.ping()
    await r.aclose()
