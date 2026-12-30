"""The container, from ``kubed.core.container``, and what QuickMCP adds to it."""

from __future__ import annotations

from .container import (
    SERVING,
    SESSION,
    SINGLETON,
    TRANSIENT,
    WORKER,
    Container,
    Recipe,
    name_of,
)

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
