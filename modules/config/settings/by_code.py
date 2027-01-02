"""What code says of the config while the app is there: a value for a setting, a name
that none has, and a setting that is registered for this container alone.

All of it has to come before the setting is read, as whoever has the old value would go
on with that (RULE-105).
"""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING, Any

from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate
from kubed.core.interfaces.setting import Setting, value_of
from kubed.core.registry import registry
from kubed.core.registry.module import BRINGING, modules_of
from kubed.core.registry.registry import read_of
from kubed.core.registry.symbols import (
    SINGLETON,
    Recipe,
    name_of,
    place_of,
)
from kubed.core.serving.references import References
from kubed.core.settings.declared import Again, Declared, declared_by, symbol
from kubed.core.settings.fields import class_in, is_setting_class
from kubed.core.settings.make import taken_apart

from .parts import Reads, reads_of
from .reading import in_a_line

if TYPE_CHECKING:
    from kubed.core.container.container import Container
    from kubed.core.settings.there import Settings

log = logging.getLogger("kubed.core")

_NEAR = 0.75  # how much alike two names are when one is taken for a mistyped other


class ByCode:
    def __init__(self, settings: Settings) -> None:
        self.meanings, self.settings = settings.meanings, settings
        # By the path below the setting, as it was given and as its type has it.
        self.sets: dict[Declared, dict[tuple[str, ...], tuple[Any, Any]]] = {}

    def _reads(self, declared: Declared) -> Reads:
        return reads_of(self.settings, self.settings.bound(declared))

    def given(self, declared: Declared) -> dict[tuple[str, ...], Any]:
        sets = self.sets.get(declared, {})
        return {path: value for path, (value, _) in sets.items()}

    def set(self, container: Container, path: str, value: Any) -> None:
        """Has code give what is at ``path``, which nobody has read."""
        value = value_of(value)
        name, *below = path.split(".")
        name = self.meanings.followed(Setting, name)
        meaning = self.settings.now(its := symbol(name))
        if meaning is None:
            if its not in self.meanings.overrides:
                self._check_new(name, below)
            log.debug("nothing declares the setting %r, which code sets", name)
            self._give(container, _Set(name, value, new=True))
            return
        made = meaning.steps[0]
        if self.settings.is_read(container, meaning):
            raise TooLate(
                f"the setting {name!r} was read already, and whoever has it goes on "
                f"with that: set {path!r} before anybody asks for it"
            )
        if (declared := declared_by(made)) is None:
            if below:
                place = place_of(made.factory) if made else "code"
                raise Miswired(
                    f"{name_of(its)} is given whole by {place}, so {path!r} can't "
                    "be set alone"
                )
            was = made.factory if made else None
            new = isinstance(was, _Set) and was.new
            self._give(container, _Set(name, value, new))
            return
        with in_a_line():
            it = self._reads(declared)
            self._check_class(it, below, value)
            found = it.key.set_by_code(
                below,
                taken_apart(value),
                schemes=container._now(References, (), None).list(),
                alone=True,
            )
        sets = self.sets.setdefault(declared, {})
        for at in found:
            # What was set before of the same, in it or around it, is over.
            for was in [w for w in sets if at[: len(w)] == w or w[: len(at)] == at]:
                del sets[was]
        sets |= found
        self.keep_secrets()

    def register(self, container: Container, given: Declared | Again) -> None:
        """One more setting. What was set by its name is checked by it then."""
        recipes, its = self.meanings.recipes, symbol(given.name.partition(".")[0])
        was = recipes.get(its)
        if was is None or not isinstance(was_set := was.factory, _Set):
            self.settings.register(container, given)
            return
        del recipes[its]
        try:
            self.settings.register(
                container,
                given,
                lambda: self.set(container, was_set.name, was_set.value),
            )
        except BaseException:
            recipes[its] = was
            raise

    def is_closed(self, name: str) -> bool:
        """Whether the setting ``name`` is one that the config file can't set."""
        given = self.meanings.recipes.get(symbol(name))
        if given is not None and isinstance(given.factory, _Set):
            return given.factory.new
        settings = self.settings
        there = settings.there().settings.get(name, ())
        made: Any = next((each.made for each in there), None)
        try:
            return made is not None and not self._reads(made).parts[0].file
        except Miswired:  # for whoever asks for it
            return False

    def keep_secrets(self) -> None:
        """Has what was set masked in the log, before somebody reads it too."""
        if (masks := sys.modules.get("kubed.core.logs.masks")) is not None:
            for declared, sets in self.sets.items():
                it = self._reads(declared)
                secret = {each.path for each in it.parts if each.sensitive}
                for path, (_, checked) in sets.items():
                    hides = ".".join((it.it.name, *path)) in secret
                    masks.keep(checked, all_of_it=hides)

    def _check_class(self, it: Reads, below: list[str], value: Any) -> None:
        """An error when ``value`` is an object of a class of settings, and not of the
        one that is at that path."""
        if not is_setting_class(type(value)):
            return
        path = ".".join((it.it.name, *below))
        there = next((each.type for each in it.parts if each.path == path), None)
        wanted = class_in(there)
        if wanted is not None and not isinstance(value, wanted):
            raise Misconfigured(
                f"{path} (code): it is a {name_of(type(value))}, and not a "
                f"{name_of(wanted)}"
            )

    def _give(self, container: Container, given: _Set) -> None:
        token = BRINGING.set(None)  # it is no thing that a module brings
        try:
            container.register(symbol(given.name), Recipe(given, SINGLETON))
        finally:
            BRINGING.reset(token)

    def _check_new(self, name: str, below: list[str]) -> None:
        """An error when ``name``, which no setting has, is hardly meant as a new one:
        another is called nearly the same, or a module that isn't loaded has it."""
        from difflib import get_close_matches

        meanings, names = self.meanings, self.meanings.labels(Setting)
        said = f"there is no setting {name!r} to set"
        for each in list(registry.CLASSIFIERS):
            if not isinstance(each, Declared) or meanings.counts(each.file):
                continue
            if read_of(each) == symbol(name) and modules_of(each.file):
                raise Missing(f"{said}: {each.place} has it, and isn't loaded")
        if near := get_close_matches(name, names, 1, _NEAR):
            raise Missing(
                f"{said}. Is it {near[0]!r}? A new one with such a name has to be "
                f"declared: config.register(setting({name!r}, ...))"
            )
        if below or not name:
            there = ", ".join(map(repr, names)) or "none"
            raise Missing(f"{said}: the settings are {there}")


class _Set:
    """Gives what code set, for a name that no declared setting has."""

    def __init__(self, name: str, value: Any, new: bool) -> None:
        self.name, self.value = name, value
        self.new = new  # and no function gives it either, so nothing but code has it
        self.__module__, self.__qualname__ = __name__, f"set({name!r}, ...)"

    is_setting = True  # and no value that is to be made one

    def __call__(self) -> Any:
        return Setting(self.name, self.value)
