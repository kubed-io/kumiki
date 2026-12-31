"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .hooks import hook
from .registry import Classifier, provide, wrap
from .running import command, worker
from .symbols import SESSION, SINGLETON, TRANSIENT, Label, Recipe, name_of

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Classifier",
    "Label",
    "Recipe",
    "command",
    "hook",
    "name_of",
    "provide",
    "worker",
    "wrap",
]
