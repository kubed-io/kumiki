"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .hooks import hook
from .inputs import Arguments
from .registry import Classifier, provide, wrap
from .running import Command, command, commands, worker
from .symbols import SESSION, SINGLETON, TRANSIENT, Label, Recipe, name_of

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Arguments",
    "Classifier",
    "Command",
    "Label",
    "Recipe",
    "command",
    "commands",
    "hook",
    "name_of",
    "provide",
    "worker",
    "wrap",
]
