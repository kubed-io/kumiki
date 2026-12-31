"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .registry import Classifier, provide, wrap
from .symbols import SESSION, SINGLETON, TRANSIENT, Label, Recipe, name_of

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Classifier",
    "Label",
    "Recipe",
    "name_of",
    "provide",
    "wrap",
]
