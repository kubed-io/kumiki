"""What ``@each`` gives in one container: which function makes the one of a name, and
with which settings.

That there are settings of a name is only known once they are read. So any label of such
a type may stand for something, and it is an error when that is asked for and isn't
there. The one with no label is the pattern: what registers it makes all of them.
"""

from __future__ import annotations

import inspect
import typing
from itertools import groupby
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import Missing, Miswired
from ..registry import registry
from ..registry.annotations import _parameters, is_kit, takes_the_rest
from ..registry.clients import Client
from ..registry.each import Each
from ..registry.inputs import input_of
from ..registry.registry import Classifier
from ..registry.symbols import (
    Label,
    Recipe,
    asked_of,
    bare_of,
    is_asked,
    is_union,
    label_of,
    name_of,
    need_of,
    place_of,
    type_of,
)
from ..registry.traits import make
from .changes import APP, MODULE, Traced

if TYPE_CHECKING:
    from .container import Container
    from .meanings import Meaning, Meanings


class NoSuchLabel(Missing):
    """The type is there, and none of it has the label."""


class NoSuchName(NoSuchLabel):
    """No ``@each`` has settings of that name. ``instead`` is what it was moved to."""

    symbol: Any = None
    instead: Any = None


class _Given:
    """A name of an ``@each``, as something that is registered: so it can be removed and
    moved as anything else."""

    recipe = None

    def __init__(self, each: Each, symbol: Any) -> None:
        self.each, self.symbol = each, symbol
        self.made, self.file, self.place = each.made, each.file, each.place

    def read(self) -> Any:
        return self.symbol

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Given) and (
            (self.each, self.symbol) == (other.each, other.symbol)
        )

    __hash__ = None  # type: ignore[assignment]


class One:
    """Makes the one of a name, as ``pattern`` makes the one without a label. ``ways``
    are the names that may be it by now, each of its ``@each``."""

    def __init__(self, symbol: Any, pattern: Recipe, ways: list[Traced]) -> None:
        self.symbol, self.pattern, self.ways = symbol, pattern, ways
        self.gave: Traced | None = None  # which it was, once that is known
        factory = pattern.factory
        # What tells whether it makes the same. An ``@each`` more or less doesn't.
        name = f"{name_of(factory)} for {label_of(symbol)!r}"
        self.__qualname__ = name.replace("<", "(").replace(">", ")")
        self.__module__ = getattr(factory, "__module__", "")
        self.__wrapped__ = factory

    def __call__(self, **needs: Any) -> Any:
        return make(self.pattern.factory, needs)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, One) and (
            (self.symbol, self.pattern, self.ways)
            == (other.symbol, other.pattern, other.ways)
        )

    def __hash__(self) -> int:
        return hash((self.symbol, self.pattern))


def _given(each: Each, symbol: Any) -> Any:
    """Any, as what traces a change takes a classifier."""
    return _Given(each, symbol)


def one_of(meaning: Meaning | None) -> One | None:
    """What makes ``meaning``, when that is an ``@each``."""
    base = meaning.steps[0] if meaning else None
    factory = base.factory if base else None
    return factory if isinstance(factory, One) else None


class Eaches:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self._there: tuple[Any, dict[Any, list[Each]]] = (None, {})
        self._ones: dict[Any, One] = {}

    def changed(self) -> None:
        self._there = (None, {})

    def of(self, bare: Any) -> list[Each]:
        """Every ``@each`` of the type ``bare``, the app's last."""
        if self._there[0] != (state := self.meanings.state()):
            there: dict[Any, list[Each]] = {}
            for each in self.meanings._classifiers():
                if isinstance(each, Each) and each.live:
                    there.setdefault(each.kind, []).append(each)
            for some in there.values():
                some.sort(key=lambda each: self.meanings.place(each.file))
            self._there = state, there
        there = self._there[1]
        return there.get(bare, []) if there else []

    # -- what a label stands for -------------------------------------------------------

    def one(self, key: Any) -> tuple[Any, Recipe] | None:
        """The symbol and the recipe of ``key``, whose label nothing registers. None
        when its type has no ``@each``."""
        if label_of(key) is None or not self.of(type_of(key)):
            return None
        meanings, symbol = self.meanings, key
        if not (ways := self._ways(key)):
            symbol = meanings.changes.follow(key)
            ways = self._ways(symbol) if symbol not in (None, key) else []
        if not ways:
            raise NoSuchLabel(
                f"nothing provides {name_of(key)}{meanings.changes.why(key)}"
            )
        pattern = self._pattern(type_of(key))
        made = One(symbol, pattern, ways)
        if self._ones.get(symbol) != made:
            self._ones[symbol] = made
        # The same object for as long as it makes the same, as what is wrapped is kept
        # by it.
        made = self._ones[symbol]
        return symbol, Recipe(made, pattern.lifetime, pattern.by, pattern.ttl)

    def _ways(self, key: Any) -> list[Traced]:
        """The names that are called ``key`` by now, if they are there."""
        bare, trace = type_of(key), self.meanings.changes.trace
        steps = self.meanings.changes.of(bare)
        names = dict.fromkeys((key, *(step.change.old for step in steps)))
        traces = [
            trace(_given(each, name))
            for each in self.of(bare)
            for name in names
            if label_of(name) is not None
        ]
        return [t for t in traces if t.gone is None and t.symbol == key]

    def _pattern(self, bare: Any) -> Recipe:
        """What makes the one without a label, or made it before that was moved. What
        takes nothing, or another of the type, only says which one the type alone stands
        for. So an app can do that, and a module's still makes the others."""
        meanings = self.meanings
        own = meanings.recipes.get(bare)
        if own is not None and _takes(own.factory, bare):
            return own
        found = [
            traced
            for some in meanings.there_are(bare)[1].values()
            for traced in some
            if bare in traced.had and isinstance(traced.made, Classifier)
        ]
        recipes = [traced.made.recipe for traced in found]
        ways = [
            traced
            for traced, recipe in zip(found, recipes, strict=True)
            if recipe and _takes(recipe.factory, bare)
        ]
        if ways := [t for t in ways if t.symbol == bare] or ways:
            return meanings._top(bare, ways).made.recipe  # type: ignore[return-value]
        each = self.of(bare)[-1]
        plain = None if found or own else meanings.plain(bare, each.made)
        if plain is not None and plain.steps[0] is not None:
            return plain.steps[0]
        said = f"nothing makes a {name_of(bare)} out of what {each.place} gives"
        if found or own:
            places = [traced.made.place for traced in found]
            places += [place_of(own.factory)] if own else []
            said += f": {' and '.join(places)} takes no settings"
        elif why := meanings.why_not(bare, each.made):
            said += f": {why}"
        raise Missing(
            said
            + meanings.changes.why(bare)
            + meanings.unreadable()
            + meanings.left_out(bare)
        )

    # -- and the type alone ------------------------------------------------------------

    def default_of(self, bare: Any) -> Any:
        """The one that the type alone stands for, when somebody named it, or None."""
        if not (eaches := self.of(bare)):
            return None
        meanings = self.meanings
        if (named := meanings.defaults.get(bare)) is not None:
            rank = APP
        else:
            theirs = {kind: symbol for _, kind, symbol in meanings._theirs}
            ranked = {
                (meanings.layer(each.file), each.default): each
                for each in eaches
                if each.default is not None
            }
            rank = max((rank for rank, _ in ranked), default=-1)
            if bare in theirs and rank <= MODULE:
                rank, named = MODULE, theirs[bare]
            elif not ranked:
                return None
            else:
                (label, each), *more = (
                    (label, each) for (r, label), each in ranked.items() if r == rank
                )
                if more:
                    others = [f"{label!r} in {each.place}" for label, each in more]
                    raise Missing(
                        f"{name_of(bare)} has more than one default: {label!r} in "
                        f"{each.place} and {' and '.join(others)}"
                    )
                named = Annotated[bare, Label(label)]
        # An app that has its own without a label said it that way.
        for traced in meanings.there_are(bare)[1].get(bare, ()):
            if meanings._rank(traced) > rank:
                return None
        return meanings.changes.now(named)

    def check_alone(self, bare: Any, meaning: Meaning) -> None:
        """An error when ``bare`` is the pattern and nothing else, as the key that it is
        made with is gone. Nobody said then which one the type alone stands for."""
        if label_of(bare) is not None or not self.of(bare) or one_of(meaning):
            return
        base, meanings = meaning.steps[0], self.meanings
        for parameter in _parameters(base.factory) if base else ():
            wanted, optional = need_of(parameter.annotation)
            if optional or (owner := meanings.giver_of(wanted)) is None:
                continue
            if not meanings.has(wanted):
                why = owner.why_not(type_of(wanted)) or (
                    f"{name_of(wanted)} isn't there{meanings.changes.why(wanted)}"
                )
                raise NoSuchLabel(
                    f"{name_of(bare)} alone stands for none of those that "
                    f"{self.of(bare)[-1].place} lists, and for one of its own {why}. "
                    "Ask for one by its label, or name the default: "
                    f"@each({name_of(bare)}, default=...)"
                )

    def since(self, one: One) -> Any:
        """What removed ``one`` or moved it since it was made."""
        if one.gave is None:
            return None
        now = self.meanings.changes.trace(one.gave.made)
        return now.gone or (now.moved if now.symbol != one.symbol else None)


def _takes(factory: Any, kind: Any) -> bool:
    return any(_may_take(each, kind) for each in _parameters(factory))


def _may_take(parameter: inspect.Parameter, kind: Any) -> bool:
    """Whether ``parameter`` may be for settings. One for another ``kind`` isn't."""
    from .container import Container

    annotation = parameter.annotation
    if takes_the_rest(parameter) or is_kit(annotation):
        return False
    if annotation in (parameter.empty, registry.THE_CONTAINER):
        return False
    if input_of(parameter) is not None:
        return False
    return type_of(need_of(annotation)[0]) not in (kind, Container)


# -- the settings of one ---------------------------------------------------------------


async def settings_of(
    container: Container, one: One, path: tuple[Any, ...]
) -> dict[str, Any]:
    """The parameter of the pattern that gets the settings of ``one``, and those. The
    app's are looked at first, and a module's only when it has none of that name."""
    meanings, kind = container.meanings, type_of(one.symbol)
    for _, layer in groupby(
        sorted(one.ways, key=meanings._rank, reverse=True), key=meanings._rank
    ):
        found = []
        for way in layer:
            made: Any = way.made
            given = await listed(container, made.each, path)
            if (name := label_of(made.symbol)) in given:
                found.append((way, given[name]))
        if len(found) > 1:
            places = " and ".join(way.made.place for way, _ in found)
            raise Missing(f"more than one has {name_of(one.symbol)}: {places}")
        for way, settings in found:
            one.gave = way
            name, asked = _parameter(one, way, settings)
            bare = type_of(need_of(asked)[0])
            if is_asked(asked) and (owner := meanings.giver_of(bare)) is not None:
                called = Annotated[bare, Label(label_of(one.symbol) or "")]
                settings = owner.kept(called, settings, way.made.place)
            return {name: settings}
    labels = dict.fromkeys(await all_names(container, kind, path))
    there = ", ".join(sorted(map(repr, labels)))
    places = " and ".join(each.place for each in meanings.eaches.of(kind))
    error = NoSuchName(
        f"nothing provides {name_of(one.symbol)}: "
        + (f"the labels are {there}, by {places}" if there else f"{places} lists none")
    )
    error.symbol = one.symbol
    instead = meanings.changes.follow(one.symbol)
    error.instead = instead if instead != one.symbol else None
    raise error


async def listed(
    container: Container, each: Each, path: tuple[Any, ...] = ()
) -> dict[Any, Any]:
    from .container import _cycle
    from .meanings import Meaning

    each.read()
    if each in path:  # it asks for all of what it lists
        raise _cycle((*path, each))
    return await container._resolved(Meaning(each, each.recipe), (*path, each))


async def all_names(
    container: Container, kind: Any, path: tuple[Any, ...] = ()
) -> list[str]:
    """What ``container.names`` lists, and the names of every ``@each``."""
    meanings = container.meanings
    if kind is Client:
        return await meanings.clients.names(container, path)
    found = dict.fromkeys(container.names(kind))
    for each in meanings.eaches.of(kind):
        for name in await listed(container, each, path):
            traced = meanings.changes.trace(_given(each, Annotated[kind, Label(name)]))
            if traced.gone is None and (label := label_of(traced.symbol)) is not None:
                found[label] = None
    return list(found)


def _parameter(one: One, way: Traced, settings: Any) -> tuple[str, Any]:
    """The name of the one parameter that ``settings`` are for, by their type, and what
    it asks for: one of that very type, or else one of a type above it."""
    factory, kind = one.pattern.factory, type_of(one.symbol)
    fits: dict[int, list[inspect.Parameter]] = {}
    for parameter in _parameters(factory):
        if _may_take(parameter, kind):
            wanted = parameter.annotation
            if is_asked(wanted):
                wanted = asked_of(wanted)
            fits.setdefault(_fit(settings, wanted), []).append(parameter)
    fits.pop(0, None)
    best = fits[max(fits)] if fits else []
    if len(best) == 1:
        return best[0].name, best[0].annotation
    what = f"the settings of {label_of(way.made.symbol)!r} from {way.made.place}"
    did = (
        f"{' and '.join(repr(each.name) for each in best)} could each get"
        if best
        else "none is for"
    )
    raise Miswired(
        f"of the parameters of {place_of(factory)}, {did} {what}, which are "
        f"{name_of(type(settings))}"
    )


def _fit(value: Any, wanted: Any) -> int:
    """How near ``wanted`` is to the type of ``value``: 2 when it is that, 1 when it is
    above it, and 0 when it isn't, or can't be told."""
    wanted = bare_of(wanted)
    if is_union(wanted):
        return max(_fit(value, each) for each in typing.get_args(wanted))
    kind = typing.get_origin(wanted) or wanted
    if kind is object:
        return 0
    try:
        return 2 if type(value) is kind else int(isinstance(value, kind))
    except TypeError:
        return 0
