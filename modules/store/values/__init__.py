"""A store of JSON values, on the engine the ``store`` section names.

A ``Store`` keeps one JSON value per key, every key under the store's prefix. Building
one imports its engine's module, which needs ``kubed-mcp[store]``.
"""

from __future__ import annotations

from .store import Store, StoreConflict

__all__ = [
    "Store",
    "StoreConflict",
]
