"""The ``redis`` section and the ``Redis`` resource, on a ``QuickMCP``."""

from __future__ import annotations

import subprocess
import sys
from unittest import mock

import pytest

from kubed.mcp import ConfigError, Inject, QuickMCP, Source, config_schema
from kubed.mcp.redis import Redis, RedisSettings

pytestmark = pytest.mark.unit

ITEMS = [
    ("host", "REDIS_HOST", "--redis-host", "cache", "cache"),
    ("port", "REDIS_PORT", "--redis-port", "6380", 6380),
    ("db", "REDIS_DB", "--redis-db", "3", 3),
    ("username", "REDIS_USERNAME", "--redis-username", "u", "u"),
    ("password", "REDIS_PASSWORD", "--redis-password", "pw", "pw"),
    ("ssl", "REDIS_SSL", "--redis-ssl", "true", True),
]


def _value(settings: RedisSettings, name: str):
    value = getattr(settings, name)
    return value.get_secret_value() if name == "password" else value


def test_the_section_defaults():
    s = QuickMCP("t", environ={}).config.redis
    assert (s.host, s.port, s.db, s.username, s.password, s.ssl) == (
        "localhost",
        6379,
        0,
        None,
        None,
        False,
    )


@pytest.mark.parametrize(("name", "env", "arg", "raw", "value"), ITEMS)
def test_each_item_has_its_env_and_flag(name, env, arg, raw, value):
    by_env = QuickMCP("t", environ={env: raw})
    assert _value(by_env.config.redis, name) == value
    assert by_env.config_sources[f"redis.{name}"] == Source("env", env)
    by_arg = QuickMCP("t", environ={}, argv=[arg, raw])
    assert _value(by_arg.config.redis, name) == value
    assert by_arg.config_sources[f"redis.{name}"] == Source("arg", arg)


@pytest.mark.parametrize(
    ("name", "env", "raw"),
    [
        ("host", "REDIS_HOST", ""),
        ("port", "REDIS_PORT", "0"),
        ("port", "REDIS_PORT", "65536"),
        ("db", "REDIS_DB", "-1"),
    ],
)
def test_a_bad_value_is_a_load_error(name, env, raw):
    # an empty env var or flag counts as unset, so an empty host comes from the file
    if raw:
        with pytest.raises(ConfigError) as error:
            QuickMCP("t", environ={env: raw})
        assert f"redis.{name}" in str(error.value)
        assert env in str(error.value)
    else:
        with pytest.raises(ConfigError, match=rf"redis\.{name}"):
            QuickMCP("t", config={"redis": {name: raw}})


def test_the_url_is_no_item():
    schema = config_schema()
    assert "url" not in schema["$defs"]["RedisSettings"]["properties"]
    with pytest.raises(ConfigError, match=r"redis\.url"):
        QuickMCP("t", config={"redis": {"url": "x"}})
    assert QuickMCP("t", environ={"REDIS_URL": "redis://x"}).config.redis.host == (
        "localhost"
    )


async def test_the_boot_line_hides_the_password(caplog):
    import logging

    from fastmcp import Client

    with caplog.at_level(logging.INFO):
        mcp = QuickMCP("t", environ={"REDIS_PASSWORD": "s3cret"})
        async with Client(mcp.server):
            pass
    assert "redis.password=***" in caplog.text
    assert "s3cret" not in caplog.text
    assert "redis.url" not in caplog.text


async def test_nothing_is_built_until_asked():
    code = (
        "import sys\n"
        "from kubed.mcp import QuickMCP\n"
        "from kubed.mcp.redis import Redis\n"
        "QuickMCP('t', environ={})\n"
        "assert 'redis' not in sys.modules and 'redis.asyncio' not in sys.modules\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True)
    assert done.returncode == 0, done.stderr.decode()

    import redis.asyncio

    with mock.patch.object(redis.asyncio, "Redis") as built:
        mcp = QuickMCP("t", environ={})
        assert isinstance(await mcp.resolve(Redis), Redis)
        built.assert_not_called()


async def test_without_the_store_extra_it_names_the_extra(monkeypatch):
    mcp = QuickMCP("t", environ={})
    monkeypatch.setitem(sys.modules, "redis", None)
    with pytest.raises(ImportError, match=r"kubed-mcp\[store\]"):
        await (await mcp.resolve(Redis)).client()
    assert mcp.config.redis.host == "localhost"


async def test_a_server_gives_one_redis_to_whoever_asks():
    mcp = QuickMCP("t", environ={})
    seen: list = []

    @mcp.tool
    async def probe(redis: Inject[Redis]) -> str:
        seen.append(redis)
        return "ok"

    from fastmcp import Client

    async with Client(mcp.server) as client:
        await client.call_tool("probe", {})
        assert seen[0] is await mcp.resolve(Redis)


# -- the container's lifecycle (DI-10)


async def test_the_container_closes_the_clients_when_the_server_shuts_down():
    import redis.asyncio
    from fastmcp import Client

    made: list = []

    def spy(**kwargs):
        client = mock.AsyncMock()
        made.append(client)
        return client

    mcp = QuickMCP("t", environ={})
    with mock.patch.object(redis.asyncio, "Redis", side_effect=spy):
        async with Client(mcp.server):
            r = await mcp.resolve(Redis)
            await r.client()
            await r.subscriber()
            assert len(made) == 2
            for client in made:
                client.aclose.assert_not_awaited()
    for client in made:
        client.aclose.assert_awaited_once()


async def test_the_container_will_not_build_redis_without_the_loop():
    mcp = QuickMCP("t", environ={})

    def wants(redis: Redis) -> Redis:
        return redis

    with pytest.raises(LookupError, match="needs the event loop to build"):
        mcp._container.build_now(wants)
