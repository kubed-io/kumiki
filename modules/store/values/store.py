"""``Store``: one JSON value per key, under a prefix, on an engine."""

from __future__ import annotations

import inspect
import json
import logging
import math
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import Any

from kubed.core import Implementations

from ..engines.engines import Engine, _check_engine, _guarded

__all__ = ["Store", "StoreConflict"]

_log = logging.getLogger("kubed.mcp.store")

_TRIES = 10

# KEYS[1]  <prefix>:<key>
# ARGV[1]  '0': expect no key; '1': expect the key to hold exactly ARGV[2]
# ARGV[2]  the bytes read, as read ('' with '0')
# ARGV[3]  'set' or 'del'
# ARGV[4]  the bytes to write ('' with 'del')
# ARGV[5]  whole seconds to EX, or '' for no expiry
# returns  1 when written or deleted; 0 when the key no longer matches, nothing changed
_CAS = """
local cur = redis.call('GET', KEYS[1])
if ARGV[1] == '0' then
  if cur then return 0 end
elseif cur ~= ARGV[2] then
  return 0
end
if ARGV[3] == 'del' then
  redis.call('DEL', KEYS[1])
elseif ARGV[5] == '' then
  redis.call('SET', KEYS[1], ARGV[4])
else
  redis.call('SET', KEYS[1], ARGV[4], 'EX', ARGV[5])
end
return 1
"""

# KEYS[1]  <prefix>:<key>
# returns  0 when the key is missing; else 1, its bytes written again with no expiry
_PERSIST = """
local cur = redis.call('GET', KEYS[1])
if not cur then return 0 end
redis.call('SET', KEYS[1], cur)
return 1
"""

# The most whole seconds an EX takes. Redis reads EX as signed 64-bit milliseconds and
# adds the clock, so its limit is a little under 2**63 // 1000 (about 9.2e15); 2**53
# (about 9.0e15, some 285 million years) stays clear of it.
_MAX_EX = 2**53


class _Sentinel:
    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return self._name


class StoreConflict(RuntimeError):
    """An update lost to another writer on every try."""


async def _make_store(
    engines: Implementations[Engine], *, engine: str, prefix: str
) -> Store:
    """The server's ``Store``: its engine built by the container (ENT-1, ENT-10)."""
    return Store(await engines.load(engine), prefix=prefix)


def _ex(ttl: float | None) -> int | None:
    """The whole seconds to ``EX`` for ``ttl``, at least 1, or None for no expiry."""
    if ttl is None:
        return None
    try:
        ok = (
            not isinstance(ttl, bool)
            and isinstance(ttl, int | float)
            and math.isfinite(ttl)
            and ttl > 0
        )
    except OverflowError:  # an int too large for a float
        ok = False
    if not ok:
        raise ValueError(f"ttl must be a number of seconds > 0, or None; got {ttl!r}")
    seconds = max(1, math.ceil(ttl))
    if seconds > _MAX_EX:
        raise ValueError(f"ttl must be a number of seconds > 0, or None; got {ttl!r}")
    return seconds


def _glob(text: str) -> str:
    """``text`` as a ``SCAN`` pattern that matches it literally."""
    return re.sub(r"([\\*?\[\]])", r"\\\1", text)


def _channel(prefix: str, topic: str) -> str:
    """The pub/sub channel of ``topic`` under ``prefix``."""
    return f"{prefix}:bus:{topic}"


def _key(key: Any) -> str:
    if not isinstance(key, str):
        raise TypeError(f"store key must be a str; got {key!r}")
    if not key or any(c.isspace() or unicodedata.category(c) == "Cc" for c in key):
        raise ValueError(
            f"store key {key!r} is empty or holds whitespace or a control character"
        )
    return key


def _dump(key: str, value: Any, noun: str = "value") -> bytes:
    """``value`` as compact UTF-8 JSON, if it reads back equal and isn't None."""
    try:
        text = json.dumps(
            value, allow_nan=False, separators=(",", ":"), ensure_ascii=False
        )
        ok = value is not None and json.loads(text) == value
    except (TypeError, ValueError):
        ok = False
    if not ok:
        raise TypeError(
            f"the {noun} for {key!r} is not a JSON value that reads back equal"
        )
    return text.encode()


class Store:
    """JSON values by key, under ``prefix``, on ``engine``.

    Enter it with ``async with``: on a remote engine that pings the server. Every
    operation asks the engine for the running loop's client, so a store built on one
    loop works on another. It owns no client and closes none. Two stores on one engine
    and prefix share records; on ``memory`` every engine of a loop shares one
    burner-redis.
    """

    DELETE: Any = _Sentinel("Store.DELETE")
    KEEP: Any = _Sentinel("Store.KEEP")

    def __init__(self, engine: Engine, *, prefix: str) -> None:
        if not isinstance(engine, Engine):
            raise TypeError(f"Store takes an Engine, got {type(engine).__name__}")
        _check_engine(engine)
        self._engine = engine
        self._prefix = prefix
        self._reported: set[str] = set()

    async def __aenter__(self) -> Store:
        await self._ping()
        return self

    async def _ping(self) -> None:
        """On a remote engine, ping the server; nothing on another."""
        if self._engine.remote:
            async with _guarded(self._engine, "store"):
                await (await self._conn()).ping()

    async def __aexit__(self, *exc: object) -> None:
        """Closes nothing: the engine owns its clients."""

    async def _conn(self) -> Any:
        """The engine's client for the running loop."""
        return await self._engine.client()

    def _full(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    def _read(self, key: str, raw: bytes | None) -> Any:
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            if key not in self._reported:
                self._reported.add(key)
                _log.error(
                    "the store's value at %r is not JSON and reads as missing", key
                )
            return None

    async def get(self, key: str) -> Any:
        """The value at ``key``, or None when there is none or it isn't JSON."""
        full = self._full(_key(key))
        async with _guarded(self._engine, "store"):
            raw = await (await self._conn()).get(full)
        return self._read(key, raw)

    async def get_many(self, keys: Iterable[str]) -> list[Any]:
        """The values at ``keys``, in order, None for each that is missing."""
        keys = [_key(key) for key in keys]
        if not keys:
            return []
        async with _guarded(self._engine, "store"):
            raws = await (await self._conn()).mget(*(self._full(key) for key in keys))
        return [self._read(key, raw) for key, raw in zip(keys, raws, strict=True)]

    async def _notify(self, key: str) -> None:
        """Publish ``{"key": key}`` on ``changed:<key>``, as ``Bus.publish`` does.
        A failure is logged by its type, never raised: the write already stood."""
        try:
            async with _guarded(self._engine, "store"):
                await (await self._conn()).publish(
                    _channel(self._prefix, f"changed:{key}"),
                    _dump(key, {"key": key}, "message"),
                )
        except Exception as error:  # noqa: BLE001 - the write stood; never raise
            _log.warning("store: notify for %r failed: %s", key, type(error).__name__)

    async def put(
        self, key: str, value: Any, *, ttl: float | None = None, notify: bool = False
    ) -> None:
        """Write ``value`` at ``key``, replacing what was there, expiring after ``ttl``
        seconds when given. A value that JSON doesn't read back equal is a
        ``TypeError``. With ``notify``, publish ``{"key": key}`` on ``changed:<key>``
        after the write; a failed notify is logged, never raised, and the write
        stands."""
        full = self._full(_key(key))
        ex = _ex(ttl)
        data = _dump(key, value)
        async with _guarded(self._engine, "store"):
            if ex is None:
                await (await self._conn()).set(full, data)
            else:
                await (await self._conn()).set(full, data, ex=ex)
        if notify:
            await self._notify(key)

    async def delete(self, key: str, *, notify: bool = False) -> bool:
        """Remove ``key``; True when there was one. With ``notify`` and a key removed,
        publish on ``changed:<key>``; a failed notify is logged, never raised, and
        the delete stands."""
        full = self._full(_key(key))
        async with _guarded(self._engine, "store"):
            removed = bool(await (await self._conn()).delete(full))
        if removed and notify:
            await self._notify(key)
        return removed

    async def update(
        self,
        key: str,
        fn: Callable[[Any], Any | Awaitable[Any]],
        *,
        ttl: float | None = None,
        create: bool = False,
        notify: bool = False,
    ) -> Any:
        """Replace the value at ``key`` with what ``fn`` makes of it, atomically.

        ``fn`` gets the value, or None when there is none (only with ``create``), and
        may be a coroutine function. It returns the new value, ``Store.DELETE`` to
        remove the key, or ``Store.KEEP`` to write nothing. When another writer changes
        the key between the read and the write, ``fn`` is called again on the new value,
        up to ten times, then ``StoreConflict``. Returns what ``fn`` returned, the value
        kept, or None for a missing key without ``create``. With ``create`` and a stored
        value that doesn't parse, ``Store.KEEP`` returns None. With ``notify``, publish
        on ``changed:<key>`` once, after the write or delete that won (never for
        ``KEEP``, a missing key or a conflict); a failed notify is logged, never
        raised, and the write stands.
        """
        full = self._full(_key(key))
        ex = _ex(ttl)
        for _ in range(_TRIES):
            async with _guarded(self._engine, "store"):
                raw = await (await self._conn()).get(full)
            value = self._read(key, raw)
            if value is None and not create:
                return None
            result = fn(value)
            if inspect.isawaitable(result):
                result = await result
            if result is self.KEEP:
                return value
            if result is self.DELETE:
                op, data, result = "del", b"", None
            elif result is None:
                raise TypeError(
                    f"the update of {key!r} returned None; return Store.DELETE to "
                    "remove the key or Store.KEEP to leave it"
                )
            else:
                op, data = "set", _dump(key, result)
            expect = (b"0", b"") if raw is None else (b"1", raw)
            argv = (*expect, op, data, "" if ex is None else str(ex))
            async with _guarded(self._engine, "store"):
                done = await (await self._conn()).eval(_CAS, 1, full, *argv)
            if done == 1:
                if notify:
                    await self._notify(key)
                return result
        raise StoreConflict(
            f"the store's update of {key!r} lost to another writer {_TRIES} times"
        )

    async def touch(self, key: str, ttl: float | None) -> bool:
        """Expire ``key`` ``ttl`` seconds from now, or never when ``ttl`` is None; True
        when there was a key."""
        full = self._full(_key(key))
        ex = _ex(ttl)
        async with _guarded(self._engine, "store"):
            if ex is None:
                return await (await self._conn()).eval(_PERSIST, 1, full) == 1
            return bool(await (await self._conn()).expire(full, ex))

    async def keys(self, prefix: str = "") -> AsyncIterator[str]:
        """The keys that start with ``prefix``, without the store's prefix, each once.
        ``""`` lists every key. The order is the server's."""
        if not isinstance(prefix, str):
            raise TypeError(f"keys prefix must be a str; got {prefix!r}")
        match = f"{_glob(self._prefix)}:{_glob(prefix)}*"
        cut = len(self._prefix) + 1
        seen: set[str] = set()
        async with _guarded(self._engine, "store"):
            async for raw in (await self._conn()).scan_iter(match=match):
                name = (raw.decode() if isinstance(raw, bytes) else raw)[cut:]
                if name not in seen:
                    seen.add(name)
                    yield name
