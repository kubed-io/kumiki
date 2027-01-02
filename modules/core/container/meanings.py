"""What each symbol stands for in one container: which of all that is registered.

The container's own comes first, then the app's, a module's and the core's (RULE-29).
Within one layer, two for one symbol is an error for whoever asks (RULE-30). A class
that nothing registers may stand for itself (RULE-32). What wraps it goes around that
(RULE-36). It is worked out when something is asked for, and again when something was
registered since. ``changes.py`` says what was removed or moved.
"""

from __future__ import annotations

import inspect
import logging
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, NamedTuple, TypeVar

from ..errors import Missing
from ..interfaces.reference import Reference
from ..registry import changes as recorded
from ..registry import module as modules
from ..registry import registry
from ..registry.annotations import _parameters, file_of, takes_the_rest
from ..registry.clients import Client, ClientOf
from ..registry.givers import GIVERS, Giver, owner_of
from ..registry.hooks import Hook
from ..registry.inputs import Input, inputs_of
from ..registry.marks import SELF
from ..registry.module import BRINGING, modules_of
from ..registry.registry import Classifier, Unreadable, read_of
from ..registry.service import Service
from ..registry.symbols import (
    SINGLETON,
    TRANSIENT,
    Label,
    Recipe,
    all_of,
    is_asked,
    label_of,
    name_of,
    need_of,
    place_of,
    same,
    symbol_of,
    type_of,
)
from ..registry.traits import has_trait, is_trait, with_traits
from .changes import APP, CORE, MODULE, Changes, Traced, too_late
from .clients import ClientNames
from .each import Eaches, NoSuchLabel, one_of
from .methods import Methods
from .plain import is_candidate, is_interface, package_of, why_not
from .strict import Strict, implied_by

log = logging.getLogger("kubed.core")

G = TypeVar("G", bound=Giver)
T = TypeVar("T")


class Meaning(NamedTuple):
    """The symbol that a thing is kept under, and its recipe: ``None`` for a value.

    For a wrapper, ``below`` is what it is handed, and ``wraps`` is the symbol that it
    asks for that by.
    """

    symbol: Any
    recipe: Recipe | None
    below: Meaning | None = None
    wraps: Any = None

    @property
    def steps(self) -> list[Recipe | None]:
        """The recipe of what is wrapped, and then of each wrapper."""
        below = self.below.steps if self.below else []
        return [*below, self.recipe]


@dataclass(frozen=True)
class Below:
    """What something that is wrapped is kept under, as its symbol is the wrapper's. It
    is told by its factory, which is in use for as long as this is."""

    symbol: Any
    factory: int
    name: str

    def __repr__(self) -> str:
        return f"{name_of(self.symbol)} from {self.name}"


class Meanings:
    def __init__(self, app: str | None) -> None:
        self.app = app
        self.recipes: dict[Any, Recipe] = {}
        self.values: dict[Any, Any] = {}
        self.overrides: dict[Any, Any] = {}
        self.defaults: dict[Any, Any] = {}
        # What each symbol stood for when it was built, which can't change (RULE-35).
        self.built: dict[Any, Meaning] = {}
        self.strict: dict[Any, Strict] = {}
        self._said: set[str] = set()
        # The modules that were loaded into it, or None when nothing says who may.
        self.loaded: dict[Any, Any] | None = None
        self.unloaded: Callable[[], list[str]] = list
        self.file = ""
        self.changes = Changes(self)
        self.eaches = Eaches(self)
        self.clients = ClientNames(self)
        self._givers: list[Giver] = [Methods(self)]
        self._taking: set[Any] = set()  # the services whose lifetime is being found
        self._brought: list[Classifier] = []  # into this one alone
        self._theirs: list[tuple[type, Any, Any]] = []  # defaults that modules set
        self._counted: tuple[Any, dict[str, bool]] = (None, {})
        self._there: tuple[Any, list[Classifier]] = (None, [])
        self._found: tuple[Any, dict[Any, Meaning | None]] = (None, {})
        self._done: tuple[Any, dict[Any, Any]] = (None, {})

    def state(self) -> Any:
        """What decides which classifiers are this one's. It only ever grows, but for a
        module that fails to load."""
        loaded = -1 if self.loaded is None else len(self.loaded)
        brought = len(self._brought)
        there = len(registry.CLASSIFIERS), len(registry.APPS), len(modules.MODULES)
        return *there, len(recorded.CHANGES), brought, loaded

    def givers(self) -> list[Giver]:
        """What gives things in another form than they are registered in."""
        if len(self._givers) <= len(GIVERS):
            self._givers += [each(self) for each in GIVERS[len(self._givers) - 1 :]]
        return self._givers

    def its(self, giver: type[G]) -> G:
        """This one's own of that class."""
        return next(each for each in self.givers() if type(each) is giver)  # type: ignore[return-value]

    def giver_of(self, symbol: Any) -> Giver | None:
        """What alone gives ``symbol``, if it is such a thing."""
        found = owner_of(symbol)
        return found and self.its(found)

    def itself(self, symbol: Any) -> Any:
        """What ``symbol`` stands for, as a class does for what is given as it."""
        owner = self.giver_of(symbol)
        return symbol if owner is None else owner.itself(symbol)

    def check(self, annotation: Any, asker: Any) -> None:
        """An error when ``asker`` can't have what it asks for by ``annotation``."""
        if (owner := self.giver_of(need_of(annotation)[0])) is not None:
            owner.check(annotation, asker)

    def told(self, value: Any) -> Any:
        """``value`` as it is printed."""
        for each in self.givers():
            value = each.told(value)
        return value

    def _classifiers(self) -> list[Classifier]:
        """What is registered and was loaded into this one."""
        if self._there[0] != (state := self.state()):
            there = [*registry.CLASSIFIERS, *self._brought]
            self._there = state, [c for c in there if self.counts(c.file)]
        return self._there[1]

    def counts(self, file: str) -> bool:
        """Whether what ``file`` registers is for this one (RULE-90): a module's when
        that is loaded, and never another app's. With nothing that loads, all of it."""
        if self._counted[0] != (state := self.state()):
            self._counted = state, {}
        counted = self._counted[1]
        if file not in counted:
            counted[file] = self._counts(file)
        return counted[file]

    def _counts(self, file: str) -> bool:
        if self.loaded is None or file in ("__main__", self.file):
            return True
        if owners := modules_of(file, self.app):
            return any(issubclass(cls, p) for cls in self.loaded for p in owners)
        if self.layer(file) != MODULE:
            return True
        return not any(_within(file, app) for app in registry.APPS)

    def left_out(self, bare: Any) -> str:
        """What isn't loaded and may have ``bare``, to add to an error."""
        if self.loaded is None:
            return ""
        # Another setting is no help, and neither is another scheme.
        by_name = is_asked(bare) or type_of(bare) is Reference
        as_asked = symbol_of if by_name else type_of
        out = [
            place_of(c.made)
            for c in list(registry.CLASSIFIERS)
            if c.live
            and not c.wraps
            and as_asked(read_of(c)) == as_asked(bare)
            and not self.counts(c.file)
        ]
        if out:
            return f". {' and '.join(out)} gives it, and isn't loaded"
        left = ", ".join(self.unloaded())
        return f". There are modules installed and not loaded: {left}" if left else ""

    def bring(self, symbol: Any, recipe: Recipe) -> bool:
        """Whether a module gives ``symbol``, which is then kept as the module's."""
        if (module := BRINGING.get()) is None:
            return False
        self._brought.append(registry.Brought(symbol, recipe, module))
        self.changed()
        return True

    def forget(self, module: type) -> None:
        """What ``module`` brought before it failed. Others that it loaded stay."""
        self._brought = [c for c in self._brought if c.module is not module]
        self._theirs = [each for each in self._theirs if each[0] is not module]
        self.changes.forget(module)
        self.values.pop(module, None)
        self._there = self._counted = (None, {})  # type: ignore[assignment]
        self.changed()

    def keep(self, cls: type, thing: Any) -> None:
        self.values[cls] = thing
        self.changed()

    def changed(self) -> None:
        self._found = self._done = (None, {})
        self.changes.changed()
        self.eaches.changed()
        for each in self._givers:
            each.changed()

    def of(self, key: Any) -> Meaning | None:
        """What ``key`` stands for now, or None when nothing fills it."""
        if self._found[0] != (state := self.state()):
            self._found = (state, {})
        found = self._found[1]
        if key not in found:
            found[key] = self._checked(key)
        return found[key]

    def plain(self, key: Any, asker: Any) -> Meaning | None:
        """``key`` as a class that nothing registers, when ``asker`` can have it built
        (RULE-32): a function or a class, or None for the app itself. It is for what
        ``of`` finds nothing for."""
        if not is_candidate(key):
            return None
        # Kept for each file that asks, since it is for its own package alone.
        found, asked = self._found[1], (key, self._asking(asker))
        if asked not in found:
            if self.why_not(key, asker) is not None:
                return None  # not kept: an override can change it, and nothing says so
            lifetime = TRANSIENT if self._for_one_call(key, set()) else SINGLETON
            meaning = self._wrapped(Meaning(key, Recipe(key, lifetime)))
            found[asked] = self._settled(key, meaning)
        return found[asked]

    def _for_one_call(self, cls: Any, seen: set[Any]) -> bool:
        """Whether ``cls``, which nobody registered, is for one call: it takes something
        from the command line, or needs a class that does."""
        if cls in seen:
            return False
        seen.add(cls)
        if inputs_of(cls):
            return True
        needs = [need_of(each.annotation)[0] for each in _parameters(cls)]
        return any(
            is_candidate(each)
            and self._not_shared(each)
            and self._for_one_call(each, seen)
            for each in needs
        )

    def _takes_from_the_line(self, cls: Any) -> bool:
        if cls in self._taking:
            return False  # a loop, which the build names
        self._taking.add(cls)
        try:
            return self._for_one_call(cls, set())
        except Exception:  # noqa: BLE001 - what can't be read is for whoever builds it
            return False
        finally:
            self._taking.discard(cls)

    def takers(
        self, builds: Iterable[Any], needs: Iterable[Any]
    ) -> Iterator[tuple[str, list[Input]]]:
        """Who takes something from the line while ``builds`` and ``needs`` are built,
        and what, in the order that they are. Builds nothing."""
        seen: set[Any] = set()

        def takes(cls: Any) -> Iterator[tuple[str, list[Input]]]:
            if cls in seen:
                return
            seen.add(cls)
            for parameter in _parameters(cls):
                wanted = need_of(parameter.annotation)[0]
                if is_candidate(wanted) and self._not_shared(wanted):
                    yield from takes(wanted)
            if inputs := inputs_of(cls):
                yield name_of(cls), inputs

        for each in builds:
            yield from takes(each)
        for each in needs:
            if is_candidate(each) and self._not_shared(each):
                yield from takes(each)
            for cls in self._built_for(each):
                yield from takes(cls)

    def _built_for(self, key: Any) -> Iterable[Any]:
        """The classes that are built for ``key`` when it is called, as for a command
        that is a method."""
        if label_of(key) is None:
            return ()
        try:
            meaning = self.of(key)
        except LookupError:  # for whoever builds it
            return ()
        factory = meaning.recipe.factory if meaning and meaning.recipe else None
        owners = getattr(factory, "__kubed_builds__", ())
        return [cls for cls, symbol in owners if self.builds(cls, symbol)]

    def builds(self, cls: type, symbol: Any) -> bool:
        """Whether ``cls`` itself is called for ``symbol``, and so takes what it takes
        from the line: not when a function makes one, or it is there already."""
        try:
            meaning = self.of(symbol)
        except LookupError:  # for whoever builds it
            return False
        made = meaning.steps[0] if meaning else None
        return meaning is None or (made is not None and made.factory is cls)

    def gives_none(self, symbol: Any) -> str:
        """Why there is no ``symbol``, though something is there that makes it."""
        meaning = self.of(symbol)
        where = f": {_place(meaning.recipe)} gives none here" if meaning else ""
        where += self.only_itself(symbol)
        return f"needs a {name_of(symbol)}, and there is none{where}"

    def only_itself(self, symbol: Any) -> str:
        """Which class of the app's would fill ``symbol``, if that were written above
        it, or nothing."""
        if not inspect.isclass(symbol):
            return ""
        for each in registry.CLASSIFIERS:
            if not isinstance(each, Service) or not each.live or each.made is symbol:
                continue
            if issubclass(each.made, symbol):
                return (
                    f". {name_of(each.made)} extends it, and is in the container as "
                    f"itself alone: write @provide(symbol={name_of(symbol)}) above it, "
                    "not @service"
                )
        return ""

    def flags_of(self, cls: Any, seen: set[Any] | None = None) -> list[Input]:
        """The flags that building ``cls`` takes from the line: its own, and those of
        the classes that it needs and that are for one call as it is. Builds nothing."""
        seen = set() if seen is None else seen
        if cls in seen:
            return []
        seen.add(cls)
        found = [each for each in inputs_of(cls) if each.flags]
        for parameter in _parameters(cls):
            wanted = need_of(parameter.annotation)[0]
            if is_candidate(wanted) and self._not_shared(wanted):
                found += self.flags_of(wanted, seen)
        return found

    def _not_shared(self, key: Any) -> bool:
        if not self.knows(key):
            return True
        meaning = self.of(key)
        return bool(meaning and meaning.recipe) and (
            meaning.recipe.lifetime == TRANSIENT and meaning.recipe.factory is key
        )

    def why_not(self, key: Any, asker: Any) -> str | None:
        """Why ``key`` isn't built for ``asker`` though nothing registers it, or None
        when it is, or when it is no class that anyone would expect to be."""
        if not is_candidate(key):
            return None
        file = self._asking(asker)
        if not file:
            return (
                "nobody is named who asks for it, and this container doesn't know its "
                f"app: Container(app=...). Register {name_of(key)} with @provide"
            )
        package = self.home(file)
        if asker is None:
            who = f"the app, which asks for it, is {package}"
        else:
            who = f"{name_of(asker)} of {package} asks for it"
        return why_not(key, package, who, self)

    def _asking(self, asker: Any) -> str | None:
        return self.app if asker is None else file_of(asker)

    def home(self, file: str) -> str:
        """The package that ``file`` is in. ``__main__`` is the app's, and so is what
        lies beside a script."""
        apps = file == "__main__" or self._beside(file)
        return package_of(self.app if apps and self.app else file)

    def registered_as(self, cls: Any) -> Any:
        """The symbol that ``cls`` is registered under, or None."""
        for symbol, recipe in self.recipes.items():
            if recipe.factory is cls:
                return symbol
        traces = map(self.changes.trace, self.made_from(cls))
        return next((traced.symbol for traced in traces if not traced.gone), None)

    def made_from(self, cls: Any) -> list[Classifier]:
        """What files registered that gives ``cls`` itself."""
        there = self._classifiers()
        return [c for c in there if c.made is cls and c.live and c.stands_for]

    def _checked(self, key: Any) -> Meaning | None:
        was = self.built.get(key)
        if was is not None and self._outlasts(key, was):
            return was
        try:
            meaning = self.anew(key)
        except LookupError as error:
            if was is None:
                raise
            # A module that came late can make it unclear, and changes nothing for
            # whoever uses it: only the next container is refused.
            self._go_on(key, was, error)
            return was
        return meaning and self._settled(key, meaning)

    def anew(self, key: Any) -> Meaning | None:
        """What ``key`` stands for by what is registered, whatever was built."""
        meaning = self._choose(key)
        recipe = meaning.recipe if meaning else None
        if recipe and isinstance(client := recipe.factory, ClientOf):
            symbol, _ = self.clients.stands_for(client)
            if (found := self.anew(symbol)) is None:
                raise NoSuchLabel(
                    f"{name_of(key)} is {name_of(symbol)}, and nothing provides that"
                    + self.changes.why(symbol)
                )
            return found
        if meaning is None:
            return None
        self.eaches.check_alone(key, meaning)
        return self._wrapped(meaning)

    def _outlasts(self, key: Any, was: Meaning) -> bool:
        """Whether ``was`` goes on though a module removed or moved it since. An error
        when it was the app."""
        if (step := self.changes.since(was)) is None:
            return False
        if step.rank > MODULE:
            raise too_late(key, was, step)
        self._go_on(was.symbol, was, step)
        return True

    def _go_on(self, key: Any, was: Meaning, why: Any) -> None:
        self._warn(
            f"{name_of(key)} goes on as what was built from {_place(was.recipe)}: {why}"
        )

    def _warn(self, text: str) -> None:
        """Once in this container, however often it is worked out again."""
        if text not in self._said:
            self._said.add(text)
            log.warning(text)

    def _settled(self, key: Any, now: Meaning) -> Meaning:
        """What ``key`` stands for: what was built, or ``now`` when nothing is. An error
        when what is registered by now would change it for whoever has it (RULE-35)."""
        traced = self.changes.trace_of(now)
        for asked in dict.fromkeys((key, now.symbol, *(traced.had if traced else ()))):
            was = self.built.get(asked)
            if was is None:
                continue
            if asked not in (key, now.symbol) and not same(was.steps[0], now.steps[0]):
                continue  # it had that label, and by now something else has it
            if self._outlasts(asked, was):
                return was
            late = [r for r in now.steps if not any(same(r, w) for w in was.steps)]
            if not self.goes_on(was, now):
                if traced and traced.moved and traced.moved.rank == MODULE:
                    place = traced.moved.change.place
                    self._go_on(asked, was, f"{place} moves another one there")
                    return was
                came = _place(late[0] if late else now.recipe)
                raise too_late(asked, was, f"{came} was registered too late")
            for recipe in late:
                self._warn(
                    f"{name_of(now.symbol)} goes on without {_place(recipe)}, which "
                    "wraps it and came after it was built"
                )
            return was
        return now

    def goes_on(self, was: Meaning, now: Meaning) -> bool:
        """Whether what is built as ``was`` can be handed to whoever asks for ``now``:
        nothing differs but a module's wrappers, which break nobody by coming late."""
        one, other = self._firm(was), self._firm(now)
        return len(one) == len(other) and all(map(same, one, other))

    def _firm(self, meaning: Meaning) -> list[Recipe | None]:
        base, *wrappers = meaning.steps
        return [base, *(w for w in wrappers if self.layer(_module(w)) == APP)]

    def handed_out(self, key: Any, meaning: Meaning) -> None:
        """Records what ``key`` stood for. An error when what was built meanwhile is
        from something else."""
        if self.built.get(key) is not meaning:
            meaning = self._settled(key, meaning)
            self.built[key] = self.built[meaning.symbol] = meaning

    def _wrapped(self, meaning: Meaning) -> Meaning:
        """``meaning`` with every wrapper around it, each kept as long as it is."""
        wrappers = self._wrappers(meaning.symbol, one_of(meaning) is not None)
        owner, base = self.giver_of(meaning.symbol), None
        if owner is not None and meaning.recipe is not None:
            base = meaning.recipe.factory
            if (made := owner.made(base, meaning.symbol)) is not base:
                meaning = meaning._replace(recipe=replace(meaning.recipe, factory=made))
        if not wrappers:
            return meaning
        symbol, kept = meaning.symbol, meaning.recipe or Recipe(None, SINGLETON)
        if meaning.recipe is not None:
            meaning = meaning._replace(symbol=_below(symbol, meaning.recipe.factory))
        for each in wrappers:
            factory = each.recipe.factory
            if owner is not None:
                factory = owner.made(factory, symbol, each.symbol, base)
            own = symbol if each is wrappers[-1] else _below(symbol, factory)
            meaning = Meaning(own, replace(kept, factory=factory), meaning, each.symbol)
        return meaning

    def _wrappers(self, symbol: Any, as_type: bool = False) -> list[Classifier]:
        """What wraps ``symbol``, the innermost first. ``as_type`` is for what is made
        as the type alone is, and so is wrapped as that too."""
        bare, found = type_of(symbol), []
        owner = self.giver_of(symbol)
        if owner is not None and not is_asked(symbol):
            return []  # what it stands for is wrapped, so that everybody has the same
        for classifier in self._classifiers():
            if classifier.wraps and classifier.live:
                read = read_of(classifier)
                if isinstance(read, Unreadable):  # or it would be left out unnoticed
                    place = place_of(classifier.made)
                    self._warn(f"what {place} wraps can't be read: {read}")
                elif (
                    read == symbol
                    or (owner is not None and owner.wraps(read, symbol))
                    or (
                        (read == bare or self.changes.now(read) == symbol)
                        and ((as_type and read == bare) or self._means(read, symbol))
                    )
                ):
                    found.append(classifier)
        # A file registers in the order that it is written in, whenever it is loaded.
        return sorted(found, key=lambda c: self.place(c.file))

    def _means(self, key: Any, symbol: Any) -> bool:
        """Whether ``key``, the type alone or a label that was moved, stands for
        ``symbol``."""
        try:
            chosen = self._choose(key)
        except (LookupError, ImportError):  # for whoever asks for the type alone
            return False
        return chosen is not None and chosen.symbol == symbol

    def nothing_below(self, key: Any) -> str:
        """The wrappers of ``key``, which nothing fills, to add to the error."""
        places = " and ".join(place_of(c.made) for c in self._wrappers(key))
        return f". There is nothing to wrap for {places}" if places else ""

    def _choose(self, key: Any) -> Meaning | None:
        if key in self.values or key in self.recipes:
            return Meaning(key, self.recipes.get(key))
        bare, strict = type_of(key), self.strict.get(type_of(key))
        if key == bare and (default := self.eaches.default_of(bare)) is not None:
            return self._choose(default)
        own, found = self.there_are(bare)
        symbols = dict.fromkeys((*own, *found))
        implied = []
        if strict is not None and strict.implies:
            implied = implied_by(self._labels_of(symbols))
        if key not in symbols and label_of(key) is not None:
            now = self.changes.follow(key)
            if now in symbols or (label_of(now) in implied):
                key = now
        if strict is not None and key not in symbols and label_of(key) in implied:
            stands = strict.implied(label_of(key))
            stands.read()
            return Meaning(key, stands.recipe)
        if key in symbols:
            symbol = key
        elif (one := self.eaches.one(key)) is not None:
            return Meaning(*one)
        elif (listed := self.clients.one(key)) is not None:
            return self._choose(listed)
        elif not symbols:
            return None
        elif label_of(key) is not None:
            raise NoSuchLabel(
                f"nothing provides {name_of(key)}: {_labels(symbols)}"
                + self.changes.why(key)
                + self.nothing_below(key)
            )
        elif (default := self._default_of(bare)) in symbols:
            symbol = default
        elif (now := self.changes.follow(bare)) in symbols:
            symbol = now
        elif self.changes.lost(bare):
            # Another one that is left may be anything, and nobody said that it will do.
            raise NoSuchLabel(
                f"nothing provides {name_of(bare)} alone: {_labels(symbols)}. Ask for "
                "one by its label, or name the default with container.set_default(...)"
                + self.changes.why(bare)
                + self.nothing_below(bare)
            )
        elif len(symbols) == 1:
            (symbol,) = symbols
        else:
            symbol = default
            if symbol not in symbols:
                told = f" and none has {label_of(symbol)!r}" if symbol else ""
                raise Missing(
                    f"{name_of(bare)} alone could be any of several{told}: "
                    f"{_labels(symbols)}. Ask for one by its label, or name the "
                    "default with container.set_default(...)"
                )
        if symbol in found and symbol not in own:
            made = self._top(symbol, found[symbol]).made
            if isinstance(made, Service) and self._takes_from_the_line(made.made):
                return Meaning(symbol, replace(made.recipe, lifetime=TRANSIENT))
            return Meaning(symbol, made.recipe)
        return Meaning(symbol, self.recipes.get(symbol))

    def _allows(self, strict: Strict, file: str) -> bool:
        if self.layer(file) != MODULE:
            return True
        theirs = self.loaded is not None and strict.modules
        return theirs and bool(modules_of(file, self.app))

    def registered(self, bare: Any) -> list[Classifier]:
        """What files registered of the type ``bare``, as they did."""
        found = [
            c
            for c in self._classifiers()
            if not c.wraps and type_of(read_of(c)) == bare and c.live
        ]
        for each in self.givers():
            if more := each.of(bare, found):
                found = [*found, *more]
        return found

    def there_are(self, bare: Any) -> tuple[list[Any], dict[Any, list[Traced]]]:
        """The symbols of the type ``bare`` that are this container's own, and what else
        is registered, by the symbol that it has by now."""
        own = [s for s in (*self.values, *self.recipes) if type_of(s) == bare]
        if bare is not Hook and not self.in_words(bare):
            return own, self._registered_now(bare)
        # Help asks for each command, and each time it would be all of them again. Of
        # other types, one that couldn't be read can be by now.
        return own, self.kept(bare, lambda: self._registered_now(bare))

    def kept(self, key: Any, work: Callable[[], T]) -> T:
        """What ``work`` gives, which is done once until something changes here."""
        if self._done[0] != (state := self.state()):
            self._done = state, {}
        if key not in (done := self._done[1]):
            done[key] = work()
        return done[key]

    def _registered_now(self, bare: Any) -> dict[Any, list[Traced]]:
        found: dict[Any, list[Traced]] = {}
        strict = self.strict.get(bare)
        for each in self.registered(bare):
            if strict is not None and not self._allows(strict, each.file):
                continue
            traced = self.changes.trace(each)
            if traced.gone is None:
                found.setdefault(traced.symbol, []).append(traced)
        return found

    def in_words(self, bare: Any) -> bool:
        """Whether labels of ``bare`` are words, and one can stand before another's."""
        strict = self.strict.get(bare)
        return strict is not None and strict.implies is not None

    def apps_own(self, bare: Any) -> frozenset[Any]:
        """The symbols of the type ``bare`` that the app has its own for."""
        there = self.registered(bare)
        apps = [read_of(c) for c in there if self.of_the_app(c.file)]
        return frozenset((*self.values, *self.recipes, *apps))

    def labels(self, bare: Any) -> list[str]:
        """The labels that there are of the type ``bare``: the core's, a module's and
        then the app's, each by file and as it is written."""
        labels = self.all_labels(bare)
        return self.clients.there(labels) if bare is Client else labels

    def all_labels(self, bare: Any) -> list[str]:
        """Those that are registered, whether anything is behind them or not."""
        own, found = self.there_are(bare)

        def place(symbol: Any) -> tuple[int, str]:
            return max(self.place(traced.made.file) for traced in found[symbol])

        labels = self._labels_of(dict.fromkeys((*sorted(found, key=place), *own)))
        if self.in_words(bare):
            labels += implied_by(labels)
        return labels

    def _labels_of(self, symbols: Iterable[Any]) -> list[str]:
        return [label for each in symbols if (label := label_of(each)) is not None]

    def owners(self, bare: Any, prefix: str) -> list[type]:
        """The classes whose commands have ``prefix`` right before their names, of what
        is loaded."""
        found = {
            getattr(traced.made, "owner", None): None
            for symbol, traces in self.there_are(bare)[1].items()
            if (label_of(symbol) or "").rpartition(" ")[0] == prefix
            for traced in traces
        }
        return [each for each in found if each is not None]

    def having(self, trait: type) -> dict[Any, bool]:
        """The symbol of each shared thing that has ``trait``, of what is loaded, and
        whether it is registered. The modules' come first and then the app's, as hooks
        go (RULE-41). What is registered counts by its type there, or by its class."""
        places: dict[Any, tuple[int, str]] = {}
        known: set[Any] = set()
        for each in self._classifiers():
            if each.live and each.stands_for and not each.wraps:
                symbol = read_of(each)
                known |= {type_of(symbol), each.made}
                traced = self.changes.trace(each)
                if traced.gone is not None:
                    continue
                symbol = traced.symbol
                if has_trait(type_of(symbol), trait) or has_trait(each.made, trait):
                    places.setdefault(symbol, self.place(each.file))
        own = {symbol: recipe.factory for symbol, recipe in self.recipes.items()}
        own |= {symbol: type(value) for symbol, value in self.values.items()}
        for symbol, made in own.items():
            known |= {type_of(symbol), made}
            if has_trait(type_of(symbol), trait) or has_trait(made, trait):
                places[symbol] = (APP, "")
        registered = set(places)
        for cls in with_traits():
            if cls in known or is_trait(cls) or inspect.isabstract(cls):
                continue
            if not self.counts(cls.__module__):
                continue
            if has_trait(cls, trait):
                places[cls] = self.place(cls.__module__)
        inorder = sorted(places, key=places.__getitem__)
        return {each: each in registered for each in inorder if self._kept(each)}

    def _kept(self, symbol: Any) -> bool:
        """Whether ``symbol`` stands for one thing that all share."""
        cls = type_of(symbol)
        meaning = self.of(symbol) or self.plain(symbol, cls)
        if meaning is None:
            log.debug("%s is left out: %s", name_of(symbol), self.why_not(symbol, cls))
            return False
        return meaning.recipe is None or meaning.recipe.lifetime == SINGLETON

    def has_commands(self, cls: Any) -> bool:
        """Whether ``cls`` is there for anybody, since commands are made from it."""
        made = [c for c in list(registry.CLASSIFIERS) if c.live]  # loaded or not
        return any(getattr(c, "owner", None) is cls for c in made)

    def place(self, file: str) -> tuple[int, str]:
        """Where ``file`` goes among all that have something to say of one thing: by
        its layer, and then by its name."""
        return self.layer(file), file

    def of_the_app(self, file: str) -> bool:
        return self.layer(file) == APP

    def _beside(self, file: str) -> bool:
        """Whether the app is a script, in no package, and ``file`` lies beside it: a
        file or a package in its folder that is no module."""
        if self.app != "__main__" or modules_of(file):
            return False
        names = "__main__", file.partition(".")[0]
        files = [getattr(sys.modules.get(name), "__file__", None) for name in names]
        if None in files:
            return False
        script, top = (Path(str(each)).absolute() for each in files)
        return (
            top.parent if top.name == "__init__.py" else top
        ).parent == script.parent

    def owner(self, file: str) -> Any:
        """Whose ``file`` is, to tell one module from another."""
        return modules_of(file, self.app) or self.home(file)

    def _rank(self, traced: Traced) -> int:
        """The layer that something counts in: its own, or that of what moved it."""
        moved = traced.moved.rank if traced.moved else CORE
        return max(self.layer(traced.made.file), moved)

    def layer(self, file: str) -> int:
        if self.app and (file == "__main__" or _within(file, self.app)):
            return APP
        if self._beside(file):
            return APP
        return CORE if _within(file, "kubed.core") else MODULE

    def _top(self, symbol: Any, found: list[Traced]) -> Traced:
        layer = max(map(self._rank, found))
        top = [traced for traced in found if self._rank(traced) == layer]
        if len(top) == 1:
            return top[0]
        places = " and ".join(traced.made.place for traced in top)
        if layer == MODULE:
            raise Missing(
                f"more than one module fills {name_of(symbol)}: {places}. What the app "
                "registers itself replaces them"
            )
        who = "the core" if layer == CORE else "the app"
        if moved := [traced.moved.change.place for traced in top if traced.moved]:
            raise Missing(
                f"{who} has more than one for {name_of(symbol)}: {places}. One was "
                f"moved there in {' and '.join(dict.fromkeys(moved))}"
            )
        raise Missing(f"{who} registers {name_of(symbol)} twice: {places}")

    def need(self, parameter: inspect.Parameter, asker: Any) -> Any:
        """The symbol that fills ``parameter`` of ``asker``, or None: nothing does. One
        with a label is asked for all the same, so that a label that nothing has is an
        error, and never the parameter's default (RULE-27)."""
        if takes_the_rest(parameter):
            return None
        if getattr(asker, SELF, None) == parameter.name:
            return symbol_of(parameter.annotation)
        whole = symbol_of(parameter.annotation)
        if self.knows(whole):
            return whole
        wanted, optional = need_of(parameter.annotation)
        if optional:
            return wanted if self.has(wanted) else None
        if label_of(wanted) is not None or owner_of(wanted) is not None:
            return wanted
        if parameter.default is parameter.empty and self.plain(wanted, asker):
            return wanted
        return None

    def has(self, key: Any) -> bool:
        """Whether something fills ``key`` with the label that it names. ``knows``
        answers for the type alone."""
        if key in self.overrides or not self.knows(key):
            return key in self.overrides
        by_type = label_of(key) is None and owner_of(key) is None
        if by_type and not self.changes.lost(key):
            return True
        try:
            return self.of(key) is not None
        except NoSuchLabel:
            return False

    def knows(self, key: Any) -> bool:
        """Whether anything provides ``key``'s type."""
        try:
            if key in self.overrides or key in self.values or key in self.recipes:
                return True
        except TypeError:  # an unhashable annotation is never a key
            return False
        bare = type_of(key)
        if is_asked(key) or (owner_of(key) and not inspect.isclass(bare)):
            return True  # so that a wrong name is an error that says so
        if any(type_of(s) == bare for s in (*self.values, *self.recipes)) or any(
            not self.changes.trace(e).gone for e in self.registered(bare)
        ):
            return True
        if label_of(key) is not None:
            return bool(self.eaches.of(bare))
        return (kind := all_of(key)) is not None and self._has_any(kind)

    def _has_any(self, kind: Any) -> bool:
        """Whether whoever asks for all of ``kind`` means what is in the container. It
        can be an argument, such as the cards of a request, unless one is here or only
        the container can have one."""
        return (
            (all_of(kind) is None and self.knows(kind))
            or bool(self.eaches.of(kind))
            or any(type_of(each) == kind for each in self.overrides)
            or is_interface(kind)
        )

    def set_default(self, bare: Any, label: str) -> None:
        symbol, was = Annotated[bare, Label(label)], self.built.get(bare)
        if was is not None and was.symbol not in (bare, self.changes.now(symbol)):
            raise too_late(bare, was)
        if (module := BRINGING.get()) is not None:
            self._theirs.append((module, bare, symbol))
        else:
            self.defaults[bare] = symbol
        self.changed()

    def _default_of(self, bare: Any) -> Any:
        """The app's, or else the one that a module set last."""
        theirs = {each: symbol for _, each, symbol in self._theirs}
        default = self.defaults.get(bare, theirs.get(bare))
        return default and self.changes.now(default)

    def followed(self, kind: Any, label: str) -> str:
        """The label that what had ``label`` was moved to, or itself."""
        if not self.changes.of(kind):
            return label
        now = label_of(self.changes.now(Annotated[kind, Label(label)]))
        return now if now is not None and now in self.labels(kind) else label

    def refuse_late(self, symbol: Any) -> None:
        """An error when the container's own ``symbol`` would change what a built one
        stands for: itself, or the type alone when another's label is its default."""
        if symbol in self.built:
            raise too_late(symbol, self.built[symbol])
        bare = type_of(symbol)
        was = self.built.get(bare)
        if was is None or (was.symbol == bare and self.knows(bare)):
            return
        if self._default_of(bare) != was.symbol:
            raise too_late(bare, was)

    def unreadable(self) -> str:
        """The factories whose type can't be read, to add to an error that one of them
        may be the reason for."""
        said = []
        for classifier in self._classifiers():
            if classifier.live and isinstance(why := read_of(classifier), Unreadable):
                said.append(f"{place_of(classifier.made)}: {why}")
        if not said:
            return ""
        return ". What these give can't be read: " + "; ".join(said)


def _below(symbol: Any, factory: Any) -> Below:
    return Below(symbol, id(factory), name_of(factory))


def _place(recipe: Recipe | None) -> str:
    return place_of(recipe.factory) if recipe else "a value"


def _module(recipe: Recipe | None) -> str:
    return getattr(recipe.factory, "__module__", "") if recipe else ""


def _within(file: str, package: str) -> bool:
    return file == package or file.startswith(f"{package}.")


def _labels(symbols: dict[Any, None]) -> str:
    labels = sorted(repr(label_of(s)) for s in symbols if label_of(s) is not None)
    called = next((type_of(s).__kubed_called__ for s in symbols if is_asked(s)), None)
    listed = [f"{called or 'the label'}s are {', '.join(labels)}"] if labels else []
    if any(label_of(s) is None for s in symbols):
        listed.append("there is one with no label")
    return ", and ".join(listed)
