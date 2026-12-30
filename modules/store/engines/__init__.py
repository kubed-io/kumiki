"""What a store, bus or inbox keeps its values on.

An engine is a class of the entry-point group ``stores.mcp.kubed.io``: ``memory``
(burner-redis, in the process) or ``redis`` (the server's ``Redis``). No engine's module
is imported at module level: it is imported when a ``Store`` is built, and needs
``kubed-mcp[store]``.
"""

from __future__ import annotations

from .engines import STORES, Engine, MemoryEngine, RedisEngine, StoreUnavailable

__all__ = [
    "STORES",
    "Engine",
    "MemoryEngine",
    "RedisEngine",
    "StoreUnavailable",
]
