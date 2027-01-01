"""What code says of the config while the app is there: a value for a key, a name that
no key has, and a key that is declared for this container alone.

All of it has to come before the key is read, as whoever has the old value would go on
with that (RULE-105).
"""

from __future__ import annotations

import logging
import sys
from difflib import get_close_matches
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import Missing, Miswired, TooLate
from ..registry import registry
from ..registry.keys import Declared, declared_by, in_a_line
from ..registry.module import BRINGING, modules_of
from ..registry.references import Reference
from ..registry.registry import load_of, read_of
from ..registry.symbols import (
    SINGLETON,
    Label,
    Property,
    Recipe,
    label_of,
    name_of,
    place_of,
)
from ..run import Run

if TYPE_CHECKING:
    from .container import Container
    from .meanings import Meaning, Meanings

log = logging.getLogger("kubed.core")

_NEAR = 0.75  # how much alike two names are when one is taken for a mistyped other


class ByCode:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        # By the path below the key, as it was given and as its type has it.
        self.sets: dict[Declared, dict[tuple[str, ...], tuple[Any, Any]]] = {}
        # Those that are read for each run, beside the container, which has none then.
        self.beside: set[Declared] = set()
        self._got: set[Any] = set()

    def given(self, declared: Declared) -> dict[tuple[str, ...], Any]:
        sets = self.sets.get(declared, {})
        return {path: value for path, (value, _) in sets.items()}

    def set(self, container: Container, path: str, value: Any) -> None:
        """Has code give what is at ``path``, which nobody has read."""
        name, *below = path.split(".")
        name = self.meanings.followed(Property, name)
        meaning = self._now(symbol := _symbol(name))
        if meaning is None:
            if symbol not in self.meanings.overrides:
                self._check_new(name, below)
            log.debug("nothing declares the config key %r, which code sets", name)
            self._give(container, _Set(name, value, new=True))
            return
        made = meaning.steps[0]
        if self._is_read(container, meaning):
            raise TooLate(
                f"the config key {name!r} was read already, and whoever has it goes on "
                f"with that: set {path!r} before anybody asks for it"
            )
        if (declared := declared_by(made)) is None:
            if below:
                place = place_of(made.factory) if made else "code"
                raise Miswired(
                    f"{name_of(symbol)} is given whole by {place}, so {path!r} can't "
                    "be set alone"
                )
            was = made.factory if made else None
            new = isinstance(was, _Set) and was.new
            self._give(container, _Set(name, value, new))
            return
        with in_a_line():
            key, schemes = (
                self.meanings.keys.named(declared),
                container.names(Reference),
            )
            found = key.set_by_code(below, value, schemes=schemes)
        sets = self.sets.setdefault(declared, {})
        for at in found:
            # What was set before of the same, in it or around it, is over.
            for was in [w for w in sets if at[: len(w)] == w or w[: len(at)] == at]:
                del sets[was]
        sets |= found
        self.keep_secrets()

    def register(self, container: Container, declared: Declared) -> None:
        """Has ``declared`` for this container alone, as if it was at the top of a file:
        of the module whose code says so, or else of the app's."""
        meanings, symbol = self.meanings, read_of(declared)
        there = self._now(symbol)
        declared.module = BRINGING.get()
        if is_apps := not (declared.module or modules_of(declared.file, meanings.app)):
            declared.file = meanings.file
            declared._load = load_of(meanings.file)
        if there and is_apps and self._is_read(container, there):
            raise TooLate(
                f"the config key {label_of(symbol)!r} was read already, so another one "
                "can't be registered in its place"
            )
        given = meanings.recipes.get(symbol)
        was_set = given.factory if given else None
        if isinstance(was_set, _Set):  # and by now there is a type to check it by
            del meanings.recipes[symbol]
        meanings._brought.append(declared)
        meanings.changed()
        try:
            meanings.of(symbol)  # which says so when there is another one
            if isinstance(was_set, _Set):
                self.set(container, was_set.name, was_set.value)
        except BaseException:
            meanings._brought.remove(declared)
            if given:
                meanings.recipes[symbol] = given
            meanings.changed()
            raise

    def got(self, symbol: Any) -> None:
        """Somebody gets ``symbol``. The container knows that of what it makes, and not
        of a value that it was given."""
        if symbol in self.meanings.values:
            self._got.add(symbol)

    def is_closed(self, name: str) -> bool:
        """Whether the key ``name`` is one that the config file can't set."""
        given = self.meanings.recipes.get(_symbol(name))
        if given is not None and isinstance(given.factory, _Set):
            return given.factory.new
        keys = self.meanings.keys
        made: Any = next((t.made for t in keys.there().keys.get(name, ())), None)
        return made is not None and not keys.named(made).file

    def keep_secrets(self) -> None:
        """Has what was set masked in the log, before somebody reads it too."""
        if (masks := sys.modules.get("kubed.core.logs.masks")) is not None:
            for sets in self.sets.values():
                for _, checked in sets.values():
                    masks.keep(checked)

    def _now(self, symbol: Any) -> Meaning | None:
        return self.meanings.of(symbol) if self.meanings.has(symbol) else None

    def _give(self, container: Container, given: _Set) -> None:
        token = BRINGING.set(None)  # it is no thing that a module brings
        try:
            container.register(_symbol(given.name), Recipe(given, SINGLETON))
        finally:
            BRINGING.reset(token)

    def _check_new(self, name: str, below: list[str]) -> None:
        """An error when ``name``, which no key has, is hardly meant as a new one:
        another is called nearly the same, or a module that isn't loaded has it."""
        meanings, names = self.meanings, self.meanings.labels(Property)
        said = f"there is no config key {name!r} to set"
        for each in list(registry.CLASSIFIERS):
            if not isinstance(each, Declared) or meanings.counts(each.file):
                continue
            if read_of(each) == _symbol(name) and modules_of(each.file):
                raise Missing(f"{said}: {each.place} has it, and isn't loaded")
        if near := get_close_matches(name, names, 1, _NEAR):
            raise Missing(
                f"{said}. Is it {near[0]!r}? A new one with such a name has to be "
                f"declared: config.register({name!r}, ...)"
            )
        if below or not name:
            there = ", ".join(map(repr, names)) or "none"
            raise Missing(f"{said}: the keys are {there}")

    def _is_read(self, container: Container, meaning: Meaning) -> bool:
        if meaning.symbol in self._got:
            return True
        if declared_by(meaning.steps[0]) in self.beside and container.values[Run].going:
            return True
        below: Meaning | None = meaning
        while below is not None:  # what wraps it may have read it
            if below.symbol in container.built or below.symbol in container.building:
                return True
            below = below.below
        return False


class _Set:
    """Gives what code set, for a name that no declared key has."""

    def __init__(self, name: str, value: Any, new: bool) -> None:
        self.name, self.value = name, value
        self.new = new  # and no function gives it either, so nothing but code has it
        self.__module__, self.__qualname__ = __name__, f"set({name!r}, ...)"

    def __call__(self) -> Any:
        return self.value


def _symbol(name: str) -> Any:
    return Annotated[Property, Label(name)]
