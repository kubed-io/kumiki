"""The ``clients.kubed.io`` group: types that a plugin fills and doesn't define.

A plugin names each by its full name (RULE-33), so the container finds the one that it
needs without importing the others. ``Group`` isn't used: it refuses the whole group
when any name is there twice, and here that matters only to whoever asks for that type.
"""

from __future__ import annotations

import sys
from importlib import metadata
from typing import Any

from ..errors import BrokenPlugin
from ..extensions.groups import _dist

GROUP = "clients.kubed.io"


class Clients:
    """The group, read from the metadata once, and not before it is needed."""

    def __init__(self) -> None:
        self._points: list[metadata.EntryPoint] | None = None

    def naming(self, wanted: Any) -> list[metadata.EntryPoint]:
        """The entries that name the type ``wanted``. Imports nothing."""
        if not isinstance(wanted, type) or wanted.__module__ == "builtins":
            return []
        if self._points is None:
            # The metadata comes in the disk's order, which differs from one machine to
            # the next, and an error names what it finds in this one.
            self._points = sorted(
                metadata.entry_points(group=GROUP),
                key=lambda point: (_dist(point), point.name),
            )
        full = f"{wanted.__module__}.{wanted.__qualname__}"
        return [
            point
            for point in self._points
            if point.name == full or _loaded(point.name) is wanted
        ]


def _loaded(name: str) -> Any:
    """What ``name`` leads to in the modules that are loaded, or None.

    A type is often defined somewhere other than where it is public:
    ``redis.asyncio.Redis`` is in ``redis.asyncio.client``.
    """
    module, _, rest = name.rpartition(".")
    while module and module not in sys.modules:
        module, _, outer = module.rpartition(".")
        rest = f"{outer}.{rest}"
    found: Any = sys.modules.get(module)
    for part in rest.split("."):
        # Not getattr, which may import what a module gives lazily.
        found = getattr(found, "__dict__", {}).get(part)
    return found


def described(point: metadata.EntryPoint) -> str:
    return f"{point.name!r} (registered by {_dist(point)})"


def load(point: metadata.EntryPoint) -> None:
    """Imports the plugin, which registers what is decorated in it."""
    try:
        point.load()
    except Exception as error:
        raise BrokenPlugin(f"{GROUP}: {described(point)} failed to import") from error
