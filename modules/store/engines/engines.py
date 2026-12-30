"""The engines of the group ``stores.mcp.kubed.io``, and what they are asked for."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, ClassVar

from kubed.core import Group

from ..connection import Redis

__all__ = ["STORES", "Engine", "MemoryEngine", "RedisEngine", "StoreUnavailable"]

# One burner-redis per event loop, process-wide, keyed by id(loop): burner-redis is
# loop-affine, so a client is never handed to a loop it was not made on.
_engines: dict[int, tuple[asyncio.AbstractEventLoop, Any]] = {}


class StoreUnavailable(RuntimeError):
    """The store's server can't be reached."""


class Engine:
    """What a store engine is: the clients a ``Store`` and ``Bus`` talk to.

    A distribution registers a subclass in the entry-point group
    ``stores.mcp.kubed.io``, under the name ``store.engine`` takes. The container
    builds it, so its ``__init__`` takes what it needs by annotation.
    """

    # True when the clients are redis-py's: their errors are guarded, and the store is
    # pinged when it is entered.
    remote: ClassVar[bool] = False

    @classmethod
    def check(cls) -> None:
        """Import what the engine needs, or raise ``ImportError``."""

    async def client(self) -> Any:
        """The running event loop's client."""
        raise NotImplementedError(
            f"{type(self).__qualname__} has no client(): "
            "a stores.mcp.kubed.io engine implements client()"
        )

    async def subscriber(self) -> Any:
        """The running event loop's client for subscriptions; ``client()`` unless the
        engine keeps a second one."""
        return await self.client()

    @property
    def where(self) -> str:
        """Where the engine keeps its values, for a message: never a credential."""
        return type(self).__name__


class MemoryEngine(Engine):
    """The process's burner-redis, one per event loop, shared by every store."""

    def __init__(self) -> None:
        pass

    @classmethod
    def check(cls) -> None:
        import burner_redis  # noqa: F401

    async def client(self) -> Any:
        import burner_redis

        for key, (loop, client) in list(_engines.items()):
            if loop.is_closed() and _engines.pop(key, None) is not None:
                with contextlib.suppress(Exception):
                    await client.aclose()
        running = asyncio.get_running_loop()
        entry = _engines.get(id(running))
        if entry is None or entry[0] is not running:
            entry = _engines[id(running)] = (running, burner_redis.BurnerRedis())
        return entry[1]

    @property
    def where(self) -> str:
        return "memory"


class RedisEngine(Engine):
    """The clients of the server's ``Redis``, which the ``Redis`` owns and closes."""

    remote = True

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @classmethod
    def check(cls) -> None:
        import redis.asyncio  # noqa: F401

    async def client(self) -> Any:
        return await self._redis.client()

    async def subscriber(self) -> Any:
        return await self._redis.subscriber()

    @property
    def where(self) -> str:
        return self._redis.address


@asynccontextmanager
async def _guarded(engine: Engine, noun: str) -> AsyncIterator[None]:
    """On a remote engine, turn its server being unreachable into ``StoreUnavailable``,
    naming ``engine.where`` and the error's type, and carrying none of its text. Every
    other error, and every error of an engine that is not remote, passes through."""
    try:
        yield
    except Exception as error:
        if engine.remote:
            from redis.exceptions import (
                ConnectionError,
                MaxConnectionsError,
                TimeoutError,
            )

            if isinstance(error, MaxConnectionsError):
                raise StoreUnavailable(
                    f"the {noun} at {engine.where} has no free connection: "
                    "the pool is full"
                ) from None
            if isinstance(error, ConnectionError | TimeoutError):
                raise StoreUnavailable(
                    f"the {noun} at {engine.where} can't be reached: "
                    f"{type(error).__name__}"
                ) from None
        raise


def _dist_of(engine: type) -> str:
    """The distribution that registers ``engine`` in ``STORES``, for a message."""
    from importlib import metadata

    for point in metadata.entry_points(group=STORES.name):
        if point.value.partition(":")[0] == engine.__module__ and point.dist:
            return point.dist.name
    return "an added engine"


def _check_engine(engine: Engine) -> None:
    """Run the engine's ``check()``; a missing dependency is an ``ImportError`` that
    names the extra. The noun is "store" for a ``Bus`` too: the extra is the store's."""
    kind = type(engine)
    try:
        kind.check()
    except ImportError as error:
        if kind.__module__ == __name__:
            raise ImportError("the store needs kubed-mcp[store]") from None
        raise ImportError(
            f"the store engine {kind.__qualname__} ({_dist_of(kind)}) "
            f"can't import {error.name or 'a dependency'}"
        ) from None


STORES = Group(
    "stores.mcp.kubed.io",
    base=Engine,
    required=True,
    distribution="kubed-store",
)
