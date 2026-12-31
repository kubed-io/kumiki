"""``Plugins``: loads plugins into one app, all that are installed or one by one."""

from __future__ import annotations

import inspect
import logging
import sys
import threading
from importlib import metadata
from typing import Any, TypeVar

from .container import Container
from .container.hooks import Starting
from .errors import BrokenPlugin, Missing, Miswired
from .extensions.groups import _dist
from .registry.plugin import BRINGING, Plugin
from .registry.registry import provided_by
from .registry.symbols import name_of, place_of

log = logging.getLogger("kubed.core")

GROUP = "plugins.kubed.io"

P = TypeVar("P", bound=Plugin)


class Plugins:
    """The loader. It is in the container, so whatever decides what is loaded can need
    it: a hook on ``Starting``, a command, or a client while it is built."""

    def __init__(self, container: Container) -> None:
        self.container = container
        self.loaded: dict[type[Plugin], Plugin] = {}
        self.started = False
        self._lock = threading.RLock()
        self._making: set[type] = set()
        self._points: dict[str, list[metadata.EntryPoint]] | None = None
        container.meanings.loaded = self.loaded
        container.meanings.unloaded = self.left

    @property
    def installed(self) -> list[str]:
        """The names of those that the installed packages list. Imports nothing."""
        return list(self._listed())

    def load_all(self) -> None:
        """Loads each that is installed."""
        for name in self.installed:
            self.load(name)

    def load(self, plugin: str | type[P]) -> P:
        """Loads one, once, and gives it: by the name that its package lists it under,
        or the class itself, which somebody imported."""
        cls: Any = self._named(plugin) if isinstance(plugin, str) else plugin
        if not (inspect.isclass(cls) and issubclass(cls, Plugin)):
            raise Miswired(f"{name_of(cls)} is no Plugin, so it can't be loaded")
        with self._lock:  # so nobody gets one that isn't loaded to the end
            if cls not in self.loaded:
                self._load(cls)
            return self.loaded[cls]  # type: ignore[return-value]

    def _load(self, cls: type[Plugin]) -> None:
        _check(cls)
        if cls in self._making:
            raise Miswired(
                f"{place_of(cls)} loads what loads it again while it is made. That "
                "belongs in on_load, when it is there"
            )
        meanings, hooks = self.container.meanings, self.container.hooks
        before = len(self._starts())
        token = BRINGING.set(cls)
        self._making.add(cls)
        try:
            made = cls(self.container)
            self._making.discard(cls)
            self.loaded[cls] = made
            meanings.keep(cls, made)
            for symbol, recipe in provided_by(made):
                self.container.register(symbol, recipe)
            made.on_load()
        except BaseException as error:
            self.loaded.pop(cls, None)
            meanings.forget(cls)
            hooks.forget(cls)
            error.add_note(f"While loading {place_of(cls)}")
            raise
        finally:
            self._making.discard(cls)
            BRINGING.reset(token)
        if self.started and len(self._starts()) > before:
            log.warning(
                "%s is loaded after the app started, so its hooks on Starting aren't "
                "called",
                name_of(cls),
            )

    def left(self) -> list[str]:
        """The names of those that are installed and not loaded."""
        listed = self._listed().items()
        return [n for n, points in listed if _there(points[0]) not in self.loaded]

    def _starts(self) -> list[Any]:
        return list(self.container.hooks.of(Starting, self.loaded.values()))

    def _listed(self) -> dict[str, list[metadata.EntryPoint]]:
        if self._points is None:
            self._points = {}
            points = metadata.entry_points(group=GROUP)
            for point in sorted(points, key=lambda each: (each.name, _dist(each))):
                self._points.setdefault(point.name, []).append(point)
        return self._points

    def _named(self, name: str) -> Any:
        if name not in self._listed():
            there = ", ".join(self.installed) or "none"
            raise Missing(f"no plugin {name!r} is installed. There is: {there}")
        point, *others = self._listed()[name]
        if others:
            by = " and ".join(_dist(each) for each in (point, *others))
            raise Miswired(f"more than one package lists a plugin {name!r}: {by}")
        try:
            return point.load()
        except Exception as error:
            raise BrokenPlugin(
                f"the plugin {name!r} (listed by {_dist(point)}) failed to import"
            ) from error


def _there(point: metadata.EntryPoint) -> Any:
    """What ``point`` leads to, or None while its module isn't imported."""
    found: Any = sys.modules.get(point.module)
    for part in point.attr.split("."):
        found = getattr(found, part, None)
    return found


def _check(cls: type[Plugin]) -> None:
    try:
        inspect.signature(cls).bind(None)
    except TypeError:
        raise Miswired(
            f"{place_of(cls)} is made with the container alone, since nothing is built "
            "for it when it is loaded. What it needs, a hook of it can need"
        ) from None
    if inspect.iscoroutinefunction(cls.on_load):
        raise Miswired(
            f"on_load of {place_of(cls)} is async, and nothing waits when a plugin is "
            "loaded. A method with @hook(Starting) can be"
        )
