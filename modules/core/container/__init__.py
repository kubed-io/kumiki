"""The container: builds what is asked for, and what that needs."""

from __future__ import annotations

from ..registry.symbols import SESSION, SINGLETON, TRANSIENT, Recipe, name_of
from .container import Container
from .hooks import Starting, Stopping

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Container",
    "Recipe",
    "Starting",
    "Stopping",
    "name_of",
]
