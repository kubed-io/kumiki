"""What each symbol stands for in one container.

It is worked out when something is asked for, and again when something was registered
since.
"""

from __future__ import annotations

from typing import Annotated, Any, NamedTuple

from ..registry.symbols import Label, Recipe, label_of, name_of, place_of, type_of


class Meaning(NamedTuple):
    """The symbol that a thing is kept under, and its recipe: ``None`` for a value."""

    symbol: Any
    recipe: Recipe | None


class Meanings:
    def __init__(self) -> None:
        self.recipes: dict[Any, Recipe] = {}
        self.values: dict[Any, Any] = {}
        self.defaults: dict[Any, Any] = {}
        # What each symbol stood for when it was built, which can't change (RULE-35).
        self.built: dict[Any, Meaning] = {}
        self._found: dict[Any, Meaning | None] = {}

    def changed(self) -> None:
        self._found = {}

    def of(self, key: Any) -> Meaning | None:
        """What ``key`` stands for now, or None when nothing fills it."""
        found = self._found
        if key not in found:
            found[key] = self._checked(key)
        return found[key]

    def _checked(self, key: Any) -> Meaning | None:
        try:
            meaning = self._choose(key)
        except LookupError as error:
            if key in self.built:
                raise _too_late(key, self.built[key], str(error)) from error
            raise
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
        symbols = [s for s in (*self.values, *self.recipes) if type_of(s) == bare]
        if not symbols:
            return None
        if label_of(key) is not None:
            raise LookupError(f"nothing provides {name_of(key)}: {_labels(symbols)}")
        if len(symbols) == 1:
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
        return Meaning(symbol, self.recipes.get(symbol))

    def knows(self, key: Any) -> bool:
        if key in self.values or key in self.recipes:
            return True
        bare = type_of(key)
        return any(type_of(s) == bare for s in (*self.values, *self.recipes))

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
        if was is None or was.symbol in (bare, symbol):
            return
        if self.defaults.get(bare) != was.symbol:
            raise _too_late(bare, was)


def differs(one: Meaning, other: Meaning) -> bool:
    return one.recipe is not other.recipe


def _labels(symbols: list[Any]) -> str:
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
