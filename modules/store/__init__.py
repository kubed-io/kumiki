"""kubed-store: JSON values, messages and inboxes, in the process or on Redis.

Each public name but ``__version__`` is imported on first use, so importing
``kubed.store``, or a folder under it, loads only what is used.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bus import Bus
    from .connection import Redis, RedisSettings
    from .engines import (
        STORES,
        Engine,
        MemoryEngine,
        RedisEngine,
        StoreUnavailable,
    )
    from .inbox import Inbox
    from .settings import StoreSettings
    from .values import Store, StoreConflict

__version__ = version("kubed-store")

__all__ = [
    "STORES",
    "Bus",
    "Engine",
    "Inbox",
    "MemoryEngine",
    "Redis",
    "RedisEngine",
    "RedisSettings",
    "Store",
    "StoreConflict",
    "StoreSettings",
    "StoreUnavailable",
]

# The folder each name is in.
_HOMES = {
    "Bus": "bus",
    "Inbox": "inbox",
    "StoreSettings": "settings",
    **dict.fromkeys(("Redis", "RedisSettings"), "connection"),
    **dict.fromkeys(("Store", "StoreConflict"), "values"),
    **dict.fromkeys(
        ("STORES", "Engine", "MemoryEngine", "RedisEngine", "StoreUnavailable"),
        "engines",
    ),
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_HOMES[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
