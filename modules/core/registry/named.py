"""A type whose things a plugin names one by one, in an entry-point group.

An entry's name is the label. So what is installed can be listed, and one of it asked
for, without importing the others.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import metadata
from typing import Annotated, Any

from ..errors import BrokenPlugin, Missing
from ..extensions.groups import _dist
from .registry import Classifier
from .symbols import Label, name_of


class Named:
    def __init__(
        self, kind: type, group: str | None, make: Callable[[str, Any], Classifier]
    ) -> None:
        self.kind, self.group, self.make = kind, group, make
        self._points: dict[str, list[metadata.EntryPoint]] | None = None
        self._made: dict[str, Classifier] = {}

    @property
    def names(self) -> list[str]:
        """From the metadata, read once and not before it is needed. Imports nothing."""
        if self._points is None:
            self._points = {}
            points = metadata.entry_points(group=self.group) if self.group else ()
            for point in sorted(points, key=lambda each: (each.name, _dist(each))):
                self._points.setdefault(point.name, []).append(point)
        return list(self._points)

    def symbol(self, name: str) -> Any:
        return Annotated[self.kind, Label(name)]

    def get(self, name: str) -> Classifier:
        """Loads the one plugin that has ``name``."""
        if name not in self._made:
            point, *others = (self._points or {})[name]
            if others:
                by = " and ".join(_dist(each) for each in (point, *others))
                raise Missing(
                    f"more than one plugin has a {name_of(self.symbol(name))}: {by}. "
                    "What the app registers itself replaces them"
                )
            try:
                found = point.load()
            except Exception as error:
                raise BrokenPlugin(
                    f"{self.group}: {name!r} (registered by {_dist(point)}) failed to "
                    "import"
                ) from error
            self._made[name] = self.make(name, found)
        return self._made[name]
