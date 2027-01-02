"""The registry: what decorators record on import, and what a symbol is."""

from __future__ import annotations

from .changes import move, remove
from .clients import Client, client
from .each import each
from .given import AppArguments
from .hooks import Hook, hook
from .inputs import Arguments
from .module import KubedModule
from .records import record
from .references import reference
from .registry import Classifier, provide, wrap
from .running import Call, Command, command, commands
from .service import service
from .symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Host,
    Label,
    Recipe,
    name_of,
    place_of,
)
from .traits import trait_of, traits
from .workers import worker

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "AppArguments",
    "Arguments",
    "Call",
    "Classifier",
    "Client",
    "Command",
    "Hook",
    "Host",
    "KubedModule",
    "Label",
    "Recipe",
    "client",
    "command",
    "commands",
    "each",
    "hook",
    "move",
    "name_of",
    "place_of",
    "provide",
    "record",
    "reference",
    "remove",
    "service",
    "trait_of",
    "traits",
    "worker",
    "wrap",
]
