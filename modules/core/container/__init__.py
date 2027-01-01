"""The container: builds what is asked for, and what that needs."""

from __future__ import annotations

from ..registry.symbols import SESSION, SINGLETON, TRANSIENT, Recipe, name_of
from .clients import Health, check_clients
from .container import Container
from .hooks import Stopping

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Container",
    "Health",
    "Recipe",
    "Stopping",
    "check_clients",
    "name_of",
]
