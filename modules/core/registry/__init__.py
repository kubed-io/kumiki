"""What the container is given: how a thing is made, and what it is asked for by."""

from __future__ import annotations

from .symbols import SESSION, SINGLETON, TRANSIENT, Label, Recipe, name_of

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Label",
    "Recipe",
    "name_of",
]
