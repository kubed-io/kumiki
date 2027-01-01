"""What each symbol stands for in one container: which of all that is registered.

The container's own comes first, then the app's, a plugin's and the core's (RULE-29).
Within one layer, two for one symbol is an error for whoever asks (RULE-30). A class
that nothing registers may stand for itself (RULE-32). What wraps it goes around that
(RULE-36). It is worked out when something is asked for, and again when something was
registered since.
"""

from __future__ import annotations

import inspect
import logging
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, NamedTuple

from ..errors import Missing, TooLate
from ..registry import plugin as plugins
from ..registry import registry
from ..registry.annotations import _parameters, module_of, takes_the_rest
from ..registry.inputs import Input, inputs_of
from ..registry.named import Named, implied_by
from ..registry.plugin import BRINGING, plugins_of
from ..registry.registry import Classifier
from ..registry.symbols import (
    SINGLETON,
    TRANSIENT,
    Label,
    Recipe,
    label_of,
    name_of,
    need_of,
    place_of,
    symbol_of,
    type_of,
)
from ..registry.traits import has_trait, is_trait, with_traits
from .plain import is_candidate, package_of, why_not

log = logging.getLogger("kubed.core")

_CORE, _PLUGIN, _APP = range(3)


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


class _NoSuchLabel(Missing):
    """The type is there, and none of it has the label."""


class Meanings:
    def __init__(self, app: str | None) -> None:
        self.app = app
        self.recipes: dict[Any, Recipe] = {}
        self.values: dict[Any, Any] = {}
        self.overrides: dict[Any, Any] = {}
        self.defaults: dict[Any, Any] = {}
        # What each symbol stood for when it was built, which can't change (RULE-35).
        self.built: dict[Any, Meaning] = {}
        self.named: dict[Any, Named] = {}
        self._said: set[str] = set()
        # The plugins that were loaded into it, or None when nothing says who may.
        self.loaded: dict[Any, Any] | None = None
        self.unloaded: Callable[[], list[str]] = list
        self.file = ""
        self._brought: list[registry.Brought] = []
        self._theirs: list[tuple[type, Any, Any]] = []  # defaults that plugins set
        self._counted: tuple[Any, dict[str, bool]] = (None, {})
        self._there: tuple[Any, list[Classifier]] = (None, [])
        self._found: tuple[Any, dict[Any, Meaning | None]] = (None, {})

    def _state(self) -> Any:
        """What decides which classifiers are this one's. It only ever grows, but for a
        plugin that fails to load."""
        used = sum(len(named.used) for named in self.named.values())
        loaded = -1 if self.loaded is None else len(self.loaded)
        brought = len(self._brought)
        there = len(registry.CLASSIFIERS), len(registry.APPS), len(plugins.PLUGINS)
        return *there, brought, loaded, used

    def _classifiers(self) -> list[Classifier]:
        """What is registered and was loaded into this one."""
        if self._there[0] != (state := self._state()):
            there = [*registry.CLASSIFIERS, *self._brought]
            self._there = state, [c for c in there if self.counts(c.module)]
        return self._there[1]

    def counts(self, module: str) -> bool:
        """Whether what ``module`` registers is for this one (RULE-90): a plugin's when
        that is loaded, and never another app's. With nothing that loads, all of it."""
        if self._counted[0] != (state := self._state()):
            self._counted = state, {}
        counted = self._counted[1]
        if module not in counted:
            counted[module] = self._counts(module)
        return counted[module]

    def _counts(self, module: str) -> bool:
        if self.loaded is None or module in ("__main__", self.file):
            return True
        if owners := plugins_of(module, self.app):
            loaded = any(issubclass(cls, p) for cls in self.loaded for p in owners)
            return loaded or self._was_named(module)
        if self._layer(module) != _PLUGIN:
            return True
        return not any(_within(module, app) for app in registry.APPS)

    def _was_named(self, module: str) -> bool:
        """Whether ``module`` is in a package that one of the groups led to, as the one
        of a command does when its word is typed."""
        led = [
            named.entries[name][0].module
            for named in self.named.values()
            for name in named.used
        ]
        return self.home(module) in map(self.home, led)

    def left_out(self, bare: Any) -> str:
        """What isn't loaded and may have ``bare``, to add to an error."""
        if self.loaded is None:
            return ""
        out = [
            place_of(c.made)
            for c in list(registry.CLASSIFIERS)
            if c.live
            and not c.wraps
            and type_of(_read(c)) == type_of(bare)
            and not self.counts(c.module)
        ]
        if out:
            return f". {' and '.join(out)} gives it, and isn't loaded"
        left = ", ".join(self.unloaded())
        return f". There are plugins installed and not loaded: {left}" if left else ""

    def bring(self, symbol: Any, recipe: Recipe) -> bool:
        """Whether a plugin gives ``symbol``, which is then kept as the plugin's."""
        if (plugin := BRINGING.get()) is None:
            return False
        self._brought.append(registry.Brought(symbol, recipe, plugin))
        self.changed()
        return True

    def forget(self, plugin: type) -> None:
        """What ``plugin`` brought before it failed. Others that it loaded stay."""
        self._brought = [c for c in self._brought if c.plugin is not plugin]
        self._theirs = [each for each in self._theirs if each[0] is not plugin]
        self.values.pop(plugin, None)
        self._there = self._counted = (None, {})  # type: ignore[assignment]
        self.changed()

    def keep(self, cls: type, thing: Any) -> None:
        self.values[cls] = thing
        self.changed()

    def changed(self) -> None:
        self._found = (None, {})

    def of(self, key: Any) -> Meaning | None:
        """What ``key`` stands for now, or None when nothing fills it."""
        if self._found[0] != (state := self._state()):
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
        # Kept for each module that asks, since it is for its own package alone.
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
        return getattr(factory, "__kubed_builds__", ())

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
        module = self._asking(asker)
        if not module:
            return (
                "nobody is named who asks for it, and this container doesn't know its "
                f"app: Container(app=...). Register {name_of(key)} with @provide"
            )
        package = self.home(module)
        if asker is None:
            who = f"the app, which asks for it, is {package}"
        else:
            who = f"{name_of(asker)} of {package} asks for it"
        return why_not(key, package, who, self)

    def _asking(self, asker: Any) -> str | None:
        return self.app if asker is None else module_of(asker)

    def home(self, module: str) -> str:
        """The package that ``module`` is in. ``__main__`` is the app's, and so is what
        lies beside a script."""
        apps = module == "__main__" or self._beside(module)
        return package_of(self.app if apps and self.app else module)

    def registered_as(self, cls: Any) -> Any:
        """The symbol that ``cls`` is registered under, or None."""
        for symbol, recipe in self.recipes.items():
            if recipe.factory is cls:
                return symbol
        for classifier in self._classifiers():
            if classifier.made is cls and classifier.live and classifier.stands_for:
                return _read(classifier)
        return None

    def _checked(self, key: Any) -> Meaning | None:
        try:
            meaning = self._choose(key)
        except LookupError as error:
            if key not in self.built:
                raise
            # A plugin that came late can make it unclear, and changes nothing for
            # whoever uses it: only the next container is refused.
            was = self.built[key]
            self._warn(
                f"{name_of(key)} goes on as what was built from {_place(was.recipe)}: "
                f"{error}"
            )
            return was
        return meaning and self._settled(key, self._wrapped(meaning))

    def _warn(self, text: str) -> None:
        """Once in this container, however often it is worked out again."""
        if text not in self._said:
            self._said.add(text)
            log.warning(text)

    def _settled(self, key: Any, now: Meaning) -> Meaning:
        """What ``key`` stands for: what was built, or ``now`` when nothing is. An error
        when what is registered by now would change it for whoever has it (RULE-35)."""
        for asked in (key, now.symbol):
            was = self.built.get(asked)
            if was is None:
                continue
            late = [r for r in now.steps if not any(_same(r, w) for w in was.steps)]
            if not self.goes_on(was, now):
                came = _place(late[0] if late else now.recipe)
                raise _too_late(asked, was, f"{came} was registered too late")
            for recipe in late:
                self._warn(
                    f"{name_of(now.symbol)} goes on without {_place(recipe)}, which "
                    "wraps it and came after it was built"
                )
            return was
        return now

    def goes_on(self, was: Meaning, now: Meaning) -> bool:
        """Whether what is built as ``was`` can be handed to whoever asks for ``now``:
        nothing differs but a plugin's wrappers, which break nobody by coming late."""
        one, other = self._firm(was), self._firm(now)
        return len(one) == len(other) and all(map(_same, one, other))

    def _firm(self, meaning: Meaning) -> list[Recipe | None]:
        base, *wrappers = meaning.steps
        return [base, *(w for w in wrappers if self._layer(_module(w)) == _APP)]

    def handed_out(self, key: Any, meaning: Meaning) -> None:
        """Records what ``key`` stood for. An error when what was built meanwhile is
        from something else."""
        if self.built.get(key) is not meaning:
            meaning = self._settled(key, meaning)
            self.built[key] = self.built[meaning.symbol] = meaning

    def _wrapped(self, meaning: Meaning) -> Meaning:
        """``meaning`` with every wrapper around it, each kept as long as it is."""
        wrappers = self._wrappers(meaning.symbol)
        if not wrappers:
            return meaning
        symbol, kept = meaning.symbol, meaning.recipe or Recipe(None, SINGLETON)
        if meaning.recipe is not None:
            meaning = meaning._replace(symbol=_below(symbol, meaning.recipe.factory))
        for each in wrappers:
            factory = each.recipe.factory
            own = symbol if each is wrappers[-1] else _below(symbol, factory)
            meaning = Meaning(own, replace(kept, factory=factory), meaning, each.symbol)
        return meaning

    def _wrappers(self, symbol: Any) -> list[Classifier]:
        """What wraps ``symbol``, the innermost first."""
        bare, found = type_of(symbol), []
        for classifier in self._classifiers():
            if classifier.wraps and classifier.live:
                read = _read(classifier)
                if isinstance(read, _Unreadable):  # or it would be left out unnoticed
                    place = place_of(classifier.made)
                    self._warn(f"what {place} wraps can't be read: {read}")
                elif read == symbol or (read == bare and self._means(bare, symbol)):
                    found.append(classifier)
        # A module registers in the order that it is written in, whenever it is loaded.
        return sorted(found, key=lambda c: self.place(c.module))

    def _means(self, bare: Any, symbol: Any) -> bool:
        """Whether the type alone stands for ``symbol``, which has a label."""
        try:
            chosen = self._choose(bare)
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
        bare = type_of(key)
        found = self._registered(bare)
        if (named := self.named.get(bare)) is not None:
            found = self._with_named(named, found)
        own = [s for s in (*self.values, *self.recipes) if type_of(s) == bare]
        symbols = dict.fromkeys((*own, *found))
        implies = named.implies if named is not None and key not in symbols else None
        if implies and label_of(key) in implied_by(self._labels_of(symbols)):
            stands = implies(label_of(key))
            stands.read()
            return Meaning(key, stands.recipe)
        if key in symbols:
            symbol = key
        elif not symbols:
            return None
        elif label_of(key) is not None:
            raise _NoSuchLabel(
                f"nothing provides {name_of(key)}: {_labels(symbols)}"
                + self.nothing_below(key)
            )
        elif len(symbols) == 1:
            (symbol,) = symbols
        else:
            symbol = self._default_of(bare)
            if symbol not in symbols:
                told = f" and none has {label_of(symbol)!r}" if symbol else ""
                raise Missing(
                    f"{name_of(bare)} alone could be any of several{told}: "
                    f"{_labels(symbols)}. Ask for one by its label, or name the "
                    "default with container.set_default(...)"
                )
        if symbol in found and symbol not in own:
            label = label_of(symbol)
            apps = any(self._layer(c.module) == _APP for c in found[symbol])
            if named is not None and label in named.names and not apps:
                brought = named.get(label)
                if brought is None and named.implies:  # it stands before its own
                    brought = named.implies(label)
                if brought is None:
                    raise _NoSuchLabel(
                        f"nothing provides {name_of(key)}: {_labels(symbols)}"
                    )
                brought.read()
                found[symbol].append(brought)
            return Meaning(symbol, self._top(symbol, found[symbol]).recipe)
        return Meaning(symbol, self.recipes.get(symbol))

    def _decorated(self, named: Named, module: str) -> bool:
        if self._layer(module) != _PLUGIN:
            return True
        theirs = self.loaded is not None and named.group is not None
        return theirs and bool(plugins_of(module, self.app))

    def _with_named(self, named: Named, found: dict[Any, list[Classifier]]) -> Any:
        """``found``, with a place for each name in the group. What isn't the app's or
        the core's counts when it is a loaded plugin's, and else only when the group
        names it, and never for what has no group. Loads nothing."""
        for symbol, same in list(found.items()):
            found[symbol] = [c for c in same if self._decorated(named, c.module)]
            if not found[symbol]:
                del found[symbol]
        for name in named.names:
            found.setdefault(named.symbol(name), [])
        return found

    def labels(self, bare: Any) -> list[str]:
        """The labels that there are of the type ``bare``: the core's, a plugin's and
        then the app's, each by module and as it is written. Loads nothing."""
        found, named = self._registered(bare), self.named.get(bare)
        if named is not None:
            found = self._with_named(named, found)

        def place(symbol: Any) -> tuple[int, str]:
            places = (self.place(c.module) for c in found[symbol])
            return max(places, default=(_PLUGIN, ""))

        own = [s for s in (*self.values, *self.recipes) if type_of(s) == bare]
        labels = self._labels_of(dict.fromkeys((*sorted(found, key=place), *own)))
        if named is not None and named.implies:
            labels += implied_by(labels)
        return labels

    def _labels_of(self, symbols: Iterable[Any]) -> list[str]:
        return [label for each in symbols if (label := label_of(each)) is not None]

    def owners(self, bare: Any, prefix: str) -> list[type]:
        """The classes whose commands have ``prefix`` right before their names, of what
        is loaded."""
        made = [c for same in self._registered(bare).values() for c in same]
        if (named := self.named.get(bare)) is not None:
            made += [c for each in named._made.values() for c in each.values()]
        found = {
            c.owner: None
            for c in made
            if getattr(c, "owner", None)
            and (label_of(c.given) or "").rpartition(" ")[0] == prefix
        }
        return list(found)

    def having(self, trait: type) -> dict[Any, bool]:
        """The symbol of each shared thing that has ``trait``, of what is loaded, and
        whether it is registered. The plugins' come first and then the app's, as hooks
        go (RULE-41). What is registered counts by its type there, or by its class."""
        places: dict[Any, tuple[int, str]] = {}
        known: set[Any] = set()
        for each in self._classifiers():
            if each.live and each.stands_for and not each.wraps:
                symbol = _read(each)
                known |= {type_of(symbol), each.made}
                if has_trait(type_of(symbol), trait) or has_trait(each.made, trait):
                    places.setdefault(symbol, self.place(each.module))
        own = {symbol: recipe.factory for symbol, recipe in self.recipes.items()}
        own |= {symbol: type(value) for symbol, value in self.values.items()}
        for symbol, made in own.items():
            known |= {type_of(symbol), made}
            if has_trait(type_of(symbol), trait) or has_trait(made, trait):
                places[symbol] = (_APP, "")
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
        made += [
            c
            for each in self.named.values()
            for some in each._made.values()
            for c in some.values()
        ]
        return any(getattr(c, "owner", None) is cls for c in made)

    def _registered(self, bare: Any) -> dict[Any, list[Classifier]]:
        """What modules registered of the type ``bare``, by symbol."""
        found: dict[Any, list[Classifier]] = {}
        for classifier in self._classifiers():
            if classifier.wraps or not classifier.live:
                continue
            if type_of(_read(classifier)) == bare:
                found.setdefault(classifier.symbol, []).append(classifier)
        return found

    def place(self, module: str) -> tuple[int, str]:
        """Where ``module`` goes among all that have something to say of one thing: by
        its layer, and then by its name."""
        return self._layer(module), module

    def of_the_app(self, module: str) -> bool:
        return self._layer(module) == _APP

    def _beside(self, module: str) -> bool:
        """Whether the app is a script, in no package, and ``module`` lies beside it: a
        file or a package in its folder that is no plugin."""
        if self.app != "__main__" or plugins_of(module):
            return False
        names = "__main__", module.partition(".")[0]
        files = [getattr(sys.modules.get(name), "__file__", None) for name in names]
        if None in files:
            return False
        script, top = (Path(str(each)).absolute() for each in files)
        return (
            top.parent if top.name == "__init__.py" else top
        ).parent == script.parent

    def _layer(self, module: str) -> int:
        if self.app and (module == "__main__" or _within(module, self.app)):
            return _APP
        if self._beside(module):
            return _APP
        return _CORE if _within(module, "kubed.core") else _PLUGIN

    def _top(self, symbol: Any, found: list[Classifier]) -> Classifier:
        layer = max(self._layer(c.module) for c in found)
        top = [c for c in found if self._layer(c.module) == layer]
        if len(top) == 1:
            return top[0]
        places = " and ".join(place_of(c.made) for c in top)
        if layer == _PLUGIN:
            raise Missing(
                f"more than one plugin fills {name_of(symbol)}: {places}. What the app "
                "registers itself replaces them"
            )
        who = "the app" if layer == _APP else "the core"
        raise Missing(f"{who} registers {name_of(symbol)} twice: {places}")

    def need(self, parameter: inspect.Parameter, asker: Any) -> Any:
        """The symbol that fills ``parameter`` of ``asker``, or None: nothing does."""
        if takes_the_rest(parameter):
            return None
        whole = symbol_of(parameter.annotation)
        if self.knows(whole):
            return whole
        wanted, optional = need_of(parameter.annotation)
        if optional:
            return wanted if self.has(wanted) else None
        if parameter.default is parameter.empty and self.plain(wanted, asker):
            return wanted
        return None

    def has(self, key: Any) -> bool:
        """Whether something fills ``key`` with the label that it names, which only the
        plugin itself can tell. ``knows`` answers for the type, and loads nothing."""
        if label_of(key) is None or key in self.overrides:
            return self.knows(key)
        try:
            return self.of(key) is not None
        except _NoSuchLabel:
            return False

    def knows(self, key: Any) -> bool:
        """Whether anything provides ``key``'s type."""
        try:
            if key in self.overrides or key in self.values or key in self.recipes:
                return True
        except TypeError:  # an unhashable annotation is never a key
            return False
        bare = type_of(key)
        return (
            any(type_of(s) == bare for s in (*self.values, *self.recipes))
            or bool(self._registered(bare))
            or bool(bare in self.named and self.named[bare].names)
        )

    def set_default(self, bare: Any, label: str) -> None:
        symbol, was = Annotated[bare, Label(label)], self.built.get(bare)
        if was is not None and was.symbol not in (bare, symbol):
            raise _too_late(bare, was)
        if (plugin := BRINGING.get()) is not None:
            self._theirs.append((plugin, bare, symbol))
        else:
            self.defaults[bare] = symbol
        self.changed()

    def _default_of(self, bare: Any) -> Any:
        """The app's, or else the one that a plugin set last."""
        theirs = {each: symbol for _, each, symbol in self._theirs}
        return self.defaults.get(bare, theirs.get(bare))

    def refuse_late(self, symbol: Any) -> None:
        """An error when the container's own ``symbol`` would change what a built one
        stands for: itself, or the type alone when another's label is its default."""
        if symbol in self.built:
            raise _too_late(symbol, self.built[symbol])
        bare = type_of(symbol)
        was = self.built.get(bare)
        if was is None or (was.symbol == bare and self.knows(bare)):
            return
        if self._default_of(bare) != was.symbol:
            raise _too_late(bare, was)

    def unreadable(self) -> str:
        """The factories whose type can't be read, to add to an error that one of them
        may be the reason for."""
        said = []
        for classifier in self._classifiers():
            if classifier.live and isinstance(why := _read(classifier), _Unreadable):
                said.append(f"{place_of(classifier.made)}: {why}")
        if not said:
            return ""
        return ". What these give can't be read: " + "; ".join(said)


class _Unreadable(str):
    """Why a classifier's symbol can't be read. No type is equal to it."""


def _read(classifier: Classifier) -> Any:
    try:
        return classifier.read()
    except Exception as error:  # noqa: BLE001 - it is for whoever finds nothing
        return _Unreadable(error)


def _same(one: Recipe | None, other: Recipe | None) -> bool:
    """Whether two recipes make one thing. What a module defines is the same thing when
    a reload registers it again."""
    if one == other:
        return True
    names = [
        (getattr(f, "__module__", None), getattr(f, "__qualname__", "<none>"))
        for f in (recipe.factory if recipe else None for recipe in (one, other))
    ]
    return names[0] == names[1] and "<" not in names[0][1]


def _below(symbol: Any, factory: Any) -> Below:
    return Below(symbol, id(factory), name_of(factory))


def _place(recipe: Recipe | None) -> str:
    return place_of(recipe.factory) if recipe else "a value"


def _module(recipe: Recipe | None) -> str:
    return getattr(recipe.factory, "__module__", "") if recipe else ""


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _labels(symbols: dict[Any, None]) -> str:
    labels = sorted(repr(label_of(s)) for s in symbols if label_of(s) is not None)
    listed = [f"the labels are {', '.join(labels)}"] if labels else []
    if any(label_of(s) is None for s in symbols):
        listed.append("there is one with no label")
    return ", and ".join(listed)


def _too_late(key: Any, was: Meaning, now: str = "") -> TooLate:
    return TooLate(
        f"{name_of(key)} is built already, from {place_of(was.recipe.factory)}, so it "
        "can't stand for something else now" + (f": {now}" if now else "")
    )
