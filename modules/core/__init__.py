"""kubed-core: the container, and the interfaces that plugins fill.

Each public name but ``__version__`` is imported on first use, so importing
``kubed.core``, or a folder under it, loads only what is used.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .container import Container, Stopping
    from .extensions import Group, Implementations
    from .registry import (
        SESSION,
        SINGLETON,
        TRANSIENT,
        Label,
        Recipe,
        hook,
        name_of,
        provide,
        wrap,
    )
    from .resources import Connection, ConnectionProvider, Connections

__version__ = version("kubed-core")

__all__ = [
    "SESSION",
    "SINGLETON",
    "TRANSIENT",
    "Connection",
    "ConnectionProvider",
    "Connections",
    "Container",
    "Group",
    "Implementations",
    "Label",
    "Recipe",
    "Stopping",
    "hook",
    "name_of",
    "provide",
    "wrap",
]

# The folder each name is in.
_HOMES = {
    **dict.fromkeys(__all__, "registry"),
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
