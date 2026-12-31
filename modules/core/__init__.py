"""kubed-core: the container, and the interfaces that plugins fill.

Each public name but ``__version__`` is imported on first use, so importing
``kubed.core``, or a folder under it, loads only what is used.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .app import (
        App,
        CommandEnded,
        CommandStarting,
        RoundEnded,
        RoundStarting,
    )
    from .container import Container, Stopping
    from .extensions import Group, Implementations
    from .interfaces import Server
    from .registry import (
        SESSION,
        SINGLETON,
        TRANSIENT,
        Label,
        Recipe,
        command,
        hook,
        name_of,
        provide,
        worker,
        wrap,
    )
    from .resources import Connection, ConnectionProvider, Connections

__version__ = version("kubed-core")

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "App",
    "CommandEnded",
    "CommandStarting",
    "Connection",
    "ConnectionProvider",
    "Connections",
    "Container",
    "Group",
    "Implementations",
    "Label",
    "Recipe",
    "RoundEnded",
    "RoundStarting",
    "Server",
    "Stopping",
    "command",
    "hook",
    "name_of",
    "provide",
    "worker",
    "wrap",
]

# The folder each name is in.
_HOMES = {
    **dict.fromkeys(__all__, "registry"),
    **dict.fromkeys(("App", "CommandEnded", "CommandStarting"), "app"),
    **dict.fromkeys(("RoundEnded", "RoundStarting"), "app"),
    "Server": "interfaces",
    **dict.fromkeys(("Container", "Stopping"), "container"),
    **dict.fromkeys(("Group", "Implementations"), "extensions"),
    **dict.fromkeys(("Connection", "ConnectionProvider", "Connections"), "resources"),
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_HOMES[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
