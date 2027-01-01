"""The container, from ``kubed.core.container``, and what QuickMCP adds to it: it closes
what it made, and has the serving and worker lookups and the hint for an unregistered
``Docket``."""

from __future__ import annotations

import weakref
from contextvars import ContextVar
from typing import Any

from kubed.core import SESSION, SINGLETON, TRANSIENT, Recipe, name_of

from .closing import Container

__all__ = [
    "SERVING",
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "WORKER",
    "Container",
    "Recipe",
    "name_of",
]

# What an unregistered key's LookupError adds, keyed by "module.qualname", so this
# module imports nothing for the types it names.
_HINTS = {
    "docket.docket.Docket": ("pass kubed.mcp.tasks.TasksComponent() in components="),
}

# The container behind each FastMCP server, for a call that runs outside QuickMCP's
# middleware (a background task's worker): found through the request's Context.
SERVING: weakref.WeakKeyDictionary[Any, Container] = weakref.WeakKeyDictionary()

# The container a ``work`` function's worker resolves from: set by the tasks component
# before its Docket's worker task is created, so every task the worker runs inherits it.
WORKER: ContextVar[Container | None] = ContextVar("kubed_mcp_worker", default=None)
