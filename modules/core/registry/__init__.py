"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .hooks import hook
from .inputs import Arguments
from .plugin import Plugin
from .registry import Classifier, provide, wrap
from .running import Command, after, before, command, commands, worker
from .symbols import SESSION, SINGLETON, TRANSIENT, Host, Label, Recipe, name_of
from .traits import trait_of, traits

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Arguments",
    "Classifier",
    "Command",
    "Host",
    "Label",
    "Plugin",
    "Recipe",
    "after",
    "before",
    "command",
    "commands",
    "hook",
    "name_of",
    "provide",
    "trait_of",
    "traits",
    "worker",
    "wrap",
]
