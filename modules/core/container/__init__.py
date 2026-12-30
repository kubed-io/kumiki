"""The container: builds what is asked for, and what that needs."""

from __future__ import annotations

from .container import SESSION, SINGLETON, TRANSIENT, Container, Recipe, name_of

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Container",
    "Recipe",
    "name_of",
]
