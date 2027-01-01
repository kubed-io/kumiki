"""A type whose things a module names one by one, in an entry-point group.

An entry's name is the label. So what is installed can be listed, and one of it asked
for, without importing the others.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from importlib import metadata
from typing import Annotated, Any

from ..errors import BrokenExtension, Missing
from ..extensions.groups import _dist
from .registry import Classifier
from .symbols import Label, label_of, name_of


class Named:
    def __init__(
        self,
        kind: type,
        group: str | None,
        make: Callable[[str, Any], list[Classifier]],
        implies: Callable[[str], Classifier] | None = None,
    ) -> None:
        self.kind, self.group, self.make = kind, group, make
        self.implies = implies
        self._points: dict[str, list[metadata.EntryPoint]] | None = None
        self._made: dict[str, dict[str, Classifier]] = {}
        self._implied: dict[str, Classifier] = {}
        self.used: list[str] = []  # the entries that were followed

    @property
    def names(self) -> list[Entry]:
        """What is named in the metadata, and for what is loaded all that it brings.
        Imports nothing."""
        found: dict[str, Entry] = {}
        for name, (point, *_) in self.entries.items():
            made = self._made.get(name, {name: None})
            found |= {label: Entry(self, label, point, c) for label, c in made.items()}
        return list(found.values())

    @property
    def entries(self) -> dict[str, list[metadata.EntryPoint]]:
        """From the metadata, read once and not before it is needed."""
        if self._points is None:
            self._points = {}
            points = metadata.entry_points(group=self.group) if self.group else ()
            for point in sorted(points, key=lambda each: (each.name, _dist(each))):
                self._points.setdefault(point.name, []).append(point)
        return self._points

    @property
    def loaded(self) -> list[Classifier]:
        """All that the entries which were followed brought."""
        return [each for made in self._made.values() for each in made.values()]

    def symbol(self, name: str) -> Any:
        return Annotated[self.kind, Label(name)]

    def implied(self, prefix: str) -> Classifier:
        """The one thing that is there because labels begin with ``prefix``."""
        assert self.implies is not None
        if prefix not in self._implied:
            self._implied[prefix] = self.implies(prefix)
        return self._implied[prefix]

    def get(self, label: str) -> Classifier | None:
        """Loads the one module that has ``label``: the entry with the most words of
        it, as ``ecs service`` has ``ecs service find``."""
        name = max(
            (n for n in self.entries if f"{label} ".startswith(f"{n} ")), key=len
        )
        if name not in self._made:
            point, *others = self.entries[name]
            if others:
                by = " and ".join(_dist(each) for each in (point, *others))
                raise Missing(
                    f"more than one module has a {name_of(self.symbol(name))}: {by}. "
                    "What the app registers itself replaces them"
                )
            self.used.append(name)  # what is beside it counts from here on
            try:
                found = point.load()
            except Exception as error:
                raise BrokenExtension(
                    f"{self.group}: {name!r} (registered by {_dist(point)}) failed to "
                    "import"
                ) from error
            self._made[name] = {
                label_of(each.given) or "": each for each in self.make(name, found)
            }
        return self._made[name].get(label)


class Entry:
    """Something that is named in the metadata, whether its module is loaded or not."""

    def __init__(
        self,
        named: Named,
        label: str,
        point: metadata.EntryPoint,
        made: Classifier | None,
    ) -> None:
        self.label = label
        self.symbol = named.symbol(label)
        self.file = point.module
        self.recipe = made.recipe if made else None
        self.loaded = made is not None
        self.place = f"{point.value} of {_dist(point)}"

    def read(self) -> Any:
        return self.symbol


def implied_by(labels: Iterable[str]) -> list[str]:
    """Every name that stands before one of ``labels`` and isn't one itself."""
    labels = list(labels)
    words = [each.split() for each in labels]
    every = {" ".join(each[:n]): None for each in words for n in range(1, len(each))}
    return [each for each in every if each not in labels]
