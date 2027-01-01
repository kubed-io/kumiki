"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .changes import move, remove
from .clients import Client, client
from .each import each
from .hooks import hook
from .inputs import Arguments
from .keys import config, key
from .plugin import Plugin
from .records import record
from .registry import Classifier, provide, wrap
from .resources import Resource, Resources, resource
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
    place_of,
)
from .traits import trait_of, traits

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Arguments",
    "Classifier",
    "Client",
    "Command",
    "Host",
    "Label",
    "Plugin",
    "Property",
    "Recipe",
    "Resource",
    "Resources",
    "after",
    "before",
    "client",
    "command",
    "commands",
    "config",
    "each",
    "hook",
    "key",
    "move",
    "name_of",
    "place_of",
    "provide",
    "record",
    "remove",
    "resource",
    "trait_of",
    "traits",
    "worker",
    "wrap",
]
