"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .changes import move, remove
from .hooks import hook
from .inputs import Arguments
from .keys import config, key
from .plugin import Plugin
from .registry import Classifier, provide, wrap
from .running import Command, after, before, command, commands, worker
from .symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Host,
    Label,
    Property,
    Recipe,
    name_of,
)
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
    "Property",
    "Recipe",
    "after",
    "before",
    "command",
    "commands",
    "config",
    "hook",
    "key",
    "move",
    "name_of",
    "provide",
    "remove",
    "trait_of",
    "traits",
    "worker",
    "wrap",
]
