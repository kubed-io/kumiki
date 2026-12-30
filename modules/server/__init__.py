"""kubed-server: the settings and the stop of a server that listens on an address.

Each public name but ``__version__`` is imported on first use, so reading the settings
loads no uvicorn.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .settings import ServerSettings
    from .stop import Stop, stop_hook

__version__ = version("kubed-server")

__all__ = ["ServerSettings", "Stop", "stop_hook"]

# The folder each name is in.
_HOMES = {
    "ServerSettings": "settings",
    "Stop": "stop",
    "stop_hook": "stop",
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_HOMES[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
