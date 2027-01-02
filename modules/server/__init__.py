"""kubed-server: the interface of a server, and the commands that start and stop one.

It brings no server and no library. Each public name but ``__version__`` is imported on
first use.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .interface import Draining, Server, server
    from .module import ServerModule

__version__ = version("kubed-server")

__all__ = ["Draining", "Server", "ServerModule", "server"]


def __getattr__(name: str):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    home = "module" if name == "ServerModule" else "interface"
    value = getattr(import_module(f".{home}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
