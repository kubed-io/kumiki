"""What code says of the config while the app is there: a value for a setting, a name
that none has, and a setting that is declared for this container alone.

All of it has to come before the setting is read, as whoever has the old value would go
on with that (RULE-105).
"""

from __future__ import annotations

import logging
import sys
from difflib import get_close_matches
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import Misconfigured, Missing, Miswired, TooLate
from ..registry import registry
from ..registry.module import BRINGING, modules_of
from ..registry.references import Reference
from ..registry.registry import load_of, read_of
from ..registry.symbols import (
    SINGLETON,
    Label,
    Recipe,
    label_of,
    name_of,
    place_of,
)
from ..run import Run
from ..settings.declared import Bound, Declared, declared_by, in_a_line
from ..settings.fields import class_in, is_setting_class
from ..settings.held import Setting, value_of
from ..settings.make import taken_apart

if TYPE_CHECKING:
    from .container import Container
    from .meanings import Meaning, Meanings

log = logging.getLogger("kubed.core")

_NEAR = 0.75  # how much alike two names are when one is taken for a mistyped other


class ByCode:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        # By the path below the setting, as it was given and as its type has it.
        self.sets: dict[Declared, dict[tuple[str, ...], tuple[Any, Any]]] = {}
        # Those that are read for each run, beside the container, which has none then.
        self.beside: set[Declared] = set()
        self._got: set[Any] = set()

    def given(self, declared: Declared) -> dict[tuple[str, ...], Any]:
        sets = self.sets.get(declared, {})
        return {path: value for path, (value, _) in sets.items()}

    def set(self, container: Container, path: str, value: Any) -> None:
        """Has code give what is at ``path``, which nobody has read."""
        value = value_of(value)
        name, *below = path.split(".")
        name = self.meanings.followed(Setting, name)
        meaning = self._now(symbol := _symbol(name))
        if meaning is None:
            if symbol not in self.meanings.overrides:
                self._check_new(name, below)
            log.debug("nothing declares the setting %r, which code sets", name)
            self._give(container, _Set(name, value, new=True))
            return
        made = meaning.steps[0]
        if self._is_read(container, meaning):
            raise TooLate(
                f"the setting {name!r} was read already, and whoever has it goes on "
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
            it = self.meanings.settings.bound(declared)
            self._check_class(it, below, value)
            found = it.key.set_by_code(
                below, taken_apart(value), schemes=container.names(Reference)
            )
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
                f"the setting {label_of(symbol)!r} was read already, so another one "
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
        """Whether the setting ``name`` is one that the config file can't set."""
        given = self.meanings.recipes.get(_symbol(name))
        if given is not None and isinstance(given.factory, _Set):
            return given.factory.new
        settings = self.meanings.settings
        there = settings.there().settings.get(name, ())
        made: Any = next((each.made for each in there), None)
        return made is not None and not settings.bound(made).parts[0].file

    def keep_secrets(self) -> None:
        """Has what was set masked in the log, before somebody reads it too."""
        if (masks := sys.modules.get("kubed.core.logs.masks")) is not None:
            for declared, sets in self.sets.items():
                it = self.meanings.settings.bound(declared)
                secret = {each.path for each in it.parts if each.sensitive}
                for path, (_, checked) in sets.items():
                    hides = ".".join((it.name, *path)) in secret
                    masks.keep(checked, all_of_it=hides)

    def _check_class(self, it: Bound, below: list[str], value: Any) -> None:
        """An error when ``value`` is an object of a class of settings, and not of the
        one that is at that path."""
        if not is_setting_class(type(value)):
            return
        path = ".".join((it.name, *below))
        there = next((each.type for each in it.parts if each.path == path), None)
        wanted = class_in(there)
        if wanted is not None and not isinstance(value, wanted):
            raise Misconfigured(
                f"{path} (code): it is a {name_of(type(value))}, and not a "
                f"{name_of(wanted)}"
            )

    def _now(self, symbol: Any) -> Meaning | None:
        return self.meanings.of(symbol) if self.meanings.has(symbol) else None

    def _give(self, container: Container, given: _Set) -> None:
        token = BRINGING.set(None)  # it is no thing that a module brings
        try:
            container.register(_symbol(given.name), Recipe(given, SINGLETON))
        finally:
            BRINGING.reset(token)

    def _check_new(self, name: str, below: list[str]) -> None:
        """An error when ``name``, which no setting has, is hardly meant as a new one:
        another is called nearly the same, or a module that isn't loaded has it."""
        meanings, names = self.meanings, self.meanings.labels(Setting)
        said = f"there is no setting {name!r} to set"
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
            raise Missing(f"{said}: the settings are {there}")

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
    """Gives what code set, for a name that no declared setting has."""

    def __init__(self, name: str, value: Any, new: bool) -> None:
        self.name, self.value = name, value
        self.new = new  # and no function gives it either, so nothing but code has it
        self.__module__, self.__qualname__ = __name__, f"set({name!r}, ...)"

    is_setting = True  # and no value that is to be made one

    def __call__(self) -> Any:
        return Setting(self.name, self.value)


def _symbol(name: str) -> Any:
    return Annotated[Setting, Label(name)]
