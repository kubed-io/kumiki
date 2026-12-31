"""What each symbol stands for in one container: which of all that is registered.

The container's own comes first, then the app's, a plugin's and the core's (RULE-29).
Within one layer, two for one symbol is an error for whoever asks (RULE-30). A class
that nothing registers may stand for itself (RULE-32). It is worked out when something
is asked for, and again when something was registered since.
"""

from __future__ import annotations

import inspect
import logging
from typing import Annotated, Any, NamedTuple

from ..registry import registry
from ..registry.annotations import module_of, takes_the_rest
from ..registry.clients import GROUP, Clients, described, load
from ..registry.registry import Classifier
from ..registry.symbols import (
    SINGLETON,
    Label,
    Recipe,
    label_of,
    name_of,
    need_of,
    place_of,
    symbol_of,
    type_of,
)
from .plain import is_candidate, package_of, why_not

log = logging.getLogger("kubed.core")

_CORE, _PLUGIN, _APP = range(3)


class Meaning(NamedTuple):
    """The symbol that a thing is kept under, and its recipe: ``None`` for a value."""

    symbol: Any
    recipe: Recipe | None


class _NoSuchLabel(LookupError):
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
        self._clients = Clients()
        self._found: tuple[int, dict[Any, Meaning | None]] = (0, {})

    def changed(self) -> None:
        self._found = (0, {})

    def of(self, key: Any) -> Meaning | None:
        """What ``key`` stands for now, or None when nothing fills it."""
        length = len(registry.CLASSIFIERS)
        if self._found[0] != length:
            self._found = (length, {})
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
            found[asked] = Meaning(key, Recipe(key, SINGLETON))
        return found[asked]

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
        """The package that ``module`` is in. ``__main__`` is the app's."""
        return package_of(self.app if module == "__main__" and self.app else module)

    def registered_as(self, cls: Any) -> Any:
        """The symbol that ``cls`` is registered under, or None."""
        for symbol, recipe in self.recipes.items():
            if recipe.factory is cls:
                return symbol
        for classifier in list(registry.CLASSIFIERS):
            if classifier.made is cls and classifier.live:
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
            log.warning(
                "%s goes on as what was built from %s: %s",
                name_of(key),
                place_of(was.recipe.factory) if was.recipe else "a value",
                error,
            )
            return was
        if meaning is not None:
            self._compare(key, meaning)
        return meaning

    def _compare(self, key: Any, meaning: Meaning) -> None:
        for asked in (key, meaning.symbol):
            was = self.built.get(asked)
            if was is not None and differs(was, meaning):
                now = meaning.recipe
                came = place_of(now.factory) if now else "a value"
                raise _too_late(asked, was, f"{came} was registered too late")

    def handed_out(self, key: Any, meaning: Meaning) -> None:
        """Records what ``key`` stood for. An error when what was built meanwhile is
        from something else."""
        if self.built.get(key) is not meaning:
            self._compare(key, meaning)
            self.built[key] = self.built[meaning.symbol] = meaning

    def _choose(self, key: Any) -> Meaning | None:
        if key in self.values or key in self.recipes:
            return Meaning(key, self.recipes.get(key))
        bare = type_of(key)
        found = self._registered(bare)
        if not any(self._layer(c.module) == _APP for c in found.get(key, ())):
            # What is installed counts, loaded or not, so the answer doesn't depend on
            # what else was asked for before (RULE-26).
            found = self._with_plugins(bare, found)
        own = [s for s in (*self.values, *self.recipes) if type_of(s) == bare]
        symbols = dict.fromkeys((*own, *found))
        if key in symbols:
            symbol = key
        elif not symbols:
            return None
        elif label_of(key) is not None:
            raise _NoSuchLabel(f"nothing provides {name_of(key)}: {_labels(symbols)}")
        elif len(symbols) == 1:
            (symbol,) = symbols
        else:
            symbol = self.defaults.get(bare)
            if symbol not in symbols:
                told = f" and none has {label_of(symbol)!r}" if symbol else ""
                raise LookupError(
                    f"{name_of(bare)} alone could be any of several{told}: "
                    f"{_labels(symbols)}. Ask for one by its label, or name the "
                    "default with container.set_default(...)"
                )
        if symbol in found and symbol not in own:
            return Meaning(symbol, self._top(symbol, found[symbol]).recipe)
        return Meaning(symbol, self.recipes.get(symbol))

    def _registered(self, bare: Any) -> dict[Any, list[Classifier]]:
        """What modules registered of the type ``bare``, by symbol."""
        found: dict[Any, list[Classifier]] = {}
        for classifier in list(registry.CLASSIFIERS):
            if classifier.live and type_of(_read(classifier)) == bare:
                found.setdefault(classifier.symbol, []).append(classifier)
        return found

    def _with_plugins(
        self, bare: Any, found: dict[Any, list[Classifier]]
    ) -> dict[Any, list[Classifier]]:
        """``found``, with what the plugin that names ``bare`` in its metadata adds."""
        points = self._clients.naming(bare)
        if not points:
            return found
        named = " and ".join(described(point) for point in points)
        if len({point.dist.name if point.dist else None for point in points}) > 1:
            raise LookupError(
                f"{GROUP}: more than one plugin fills {name_of(bare)}: {named}. "
                "What the app registers itself replaces them"
            )
        for point in points:
            load(point)
        found = self._registered(bare)
        layers = {self._layer(c.module) for same in found.values() for c in same}
        for point in points:
            if self._layer(point.module) not in layers:
                raise LookupError(
                    f"{GROUP}: {described(point)} was loaded, and it doesn't register "
                    f"{name_of(bare)}{self.unreadable()}"
                )
        return found

    def _layer(self, module: str) -> int:
        if self.app and (module == "__main__" or _within(module, self.app)):
            return _APP
        return _CORE if _within(module, "kubed.core") else _PLUGIN

    def _top(self, symbol: Any, found: list[Classifier]) -> Classifier:
        layer = max(self._layer(c.module) for c in found)
        top = [c for c in found if self._layer(c.module) == layer]
        if len(top) == 1:
            return top[0]
        places = " and ".join(place_of(c.made) for c in top)
        if layer == _PLUGIN:
            raise LookupError(
                f"more than one plugin fills {name_of(symbol)}: {places}. What the app "
                "registers itself replaces them"
            )
        who = "the app" if layer == _APP else "the core"
        raise LookupError(f"{who} registers {name_of(symbol)} twice: {places}")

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
        """Whether anything provides ``key``'s type, or a plugin's metadata names it."""
        try:
            if key in self.overrides or key in self.values or key in self.recipes:
                return True
        except TypeError:  # an unhashable annotation is never a key
            return False
        bare = type_of(key)
        return (
            any(type_of(s) == bare for s in (*self.values, *self.recipes))
            or bool(self._registered(bare))
            or bool(self._clients.naming(bare))
        )

    def set_default(self, bare: Any, label: str) -> None:
        symbol, was = Annotated[bare, Label(label)], self.built.get(bare)
        if was is not None and was.symbol not in (bare, symbol):
            raise _too_late(bare, was)
        self.defaults[bare] = symbol
        self.changed()

    def refuse_late(self, symbol: Any) -> None:
        """An error when the container's own ``symbol`` would change what a built one
        stands for: itself, or the type alone when another's label is its default."""
        if symbol in self.built:
            raise _too_late(symbol, self.built[symbol])
        bare = type_of(symbol)
        was = self.built.get(bare)
        if was is None or (was.symbol == bare and self.knows(bare)):
            return
        if self.defaults.get(bare) != was.symbol:
            raise _too_late(bare, was)

    def unreadable(self) -> str:
        """The factories whose type can't be read, to add to an error that one of them
        may be the reason for."""
        said = []
        for classifier in list(registry.CLASSIFIERS):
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


def differs(one: Meaning, other: Meaning) -> bool:
    """Whether two meanings of one symbol are two things. What a module defines is the
    same thing when a reload registers it again."""
    if one.recipe == other.recipe:
        return False
    names = [
        (getattr(f, "__module__", None), getattr(f, "__qualname__", "<none>"))
        for f in (m.recipe.factory if m.recipe else None for m in (one, other))
    ]
    return names[0] != names[1] or "<" in names[0][1]


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _labels(symbols: dict[Any, None]) -> str:
    labels = sorted(repr(label_of(s)) for s in symbols if label_of(s) is not None)
    listed = [f"the labels are {', '.join(labels)}"] if labels else []
    if any(label_of(s) is None for s in symbols):
        listed.append("there is one with no label")
    return ", and ".join(listed)


def _too_late(key: Any, was: Meaning, now: str = "") -> RuntimeError:
    return RuntimeError(
        f"{name_of(key)} is built already, from {place_of(was.recipe.factory)}, so it "
        "can't stand for something else now" + (f": {now}" if now else "")
    )
