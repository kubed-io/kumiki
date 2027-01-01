"""The methods that count, since their class is in the container.

A class is in it when something registers it, whatever that is: ``@service``,
``@provide`` or ``@client``, on the class or on a function that gives one, a plugin that
was loaded, ``@commands``, or the container's own ``provide``. What a method becomes is
in the layer of whoever put its class there. Nothing is built or imported to find them.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from ..errors import KubedError
from ..registry import registry
from ..registry.marks import Mark, marked
from ..registry.registry import Classifier, load_of, read_of
from ..registry.running import Command
from ..registry.symbols import type_of
from ..registry.traits import is_trait

if TYPE_CHECKING:
    from .meanings import Meanings


class Methods:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self._state: Any = None
        self._there: list[tuple[type, Classifier]] = []
        # Each is made once, since what is built is told by what it was built from.
        self._made: dict[Any, Classifier] = {}

    def changed(self) -> None:
        self._state = None

    def of(self, bare: Any) -> list[Classifier]:
        """What the methods give that is of the type ``bare``."""
        if bare not in registry.KINDS:
            return []  # as for every need of an app that has none
        if self._state != (state := self.meanings.state()):
            self._state, self._there = state, []
            self._there = list(self._all())
        return [each for kind, each in self._there if kind is bare]

    def _all(self) -> Iterator[tuple[type, Classifier]]:
        places, by_commands = self._classes()
        for cls, symbols in places.items():
            for symbol in self._meant(cls, symbols):
                for name, each in marked(cls):
                    if each.kind is Command and cls in by_commands:
                        continue  # which are there with the class's name before theirs
                    yield each.kind, self._one(cls, name, symbol, symbols[symbol], each)

    def _classes(self) -> tuple[dict[type, dict[Any, str]], set[type]]:
        """The classes that have such a method: for each the symbols that stand for it,
        with the module that says so, and which of them have ``@commands``."""
        meanings = self.meanings
        places: dict[type, dict[Any, str]] = {}
        by_commands: set[type] = set()
        types: dict[Any, None] = {}
        alone: dict[type, str] = {}
        for each in meanings._classifiers():
            if not each.live:
                continue
            if (owner := getattr(each, "owner", None)) is not None:
                if _has_any(owner):
                    alone[owner] = each.module
                    if getattr(each, "attribute", "") != "__call__":
                        by_commands.add(owner)
            elif each.stands_for and not each.wraps:
                symbol = type_of(read_of(each))
                if _has_any(each.made) or _has_any(symbol):
                    types[symbol] = None
        for symbol, made in self._own():
            if _has_any(made):
                types[type_of(symbol)] = None
        for bare in types:
            for cls, symbol, module in self._standing(bare):
                if _has_any(cls):
                    places.setdefault(cls, {})[symbol] = module
        for cls, module in alone.items():
            places.setdefault(cls, {cls: module})
        return places, by_commands

    def _own(self) -> Iterator[tuple[Any, Any]]:
        """What was put in this container alone, and the class of each."""
        for symbol, value in self.meanings.values.items():
            yield symbol, type(value)
        for symbol, recipe in self.meanings.recipes.items():
            cls = recipe.factory if inspect.isclass(recipe.factory) else type_of(symbol)
            yield symbol, cls

    def _standing(self, bare: Any) -> Iterator[tuple[Any, Any, str]]:
        """What each symbol of the type ``bare`` stands for: its class, the symbol, and
        the module of whoever registered it."""
        meanings = self.meanings
        own, found = meanings.there_are(bare)
        for symbol, cls in self._own():
            if symbol in own:
                theirs = getattr(cls, "__kubed_plugin__", False)
                yield cls, symbol, cls.__module__ if theirs else meanings.app or ""
        for symbol, traces in found.items():
            top = max(map(meanings._rank, traces))
            for traced in traces:
                made = traced.made
                if symbol in own or meanings._rank(traced) != top:
                    continue
                if isinstance(made, Classifier):
                    cls = made.made if inspect.isclass(made.made) else type_of(symbol)
                    yield cls, symbol, made.module

    def _meant(self, cls: type, symbols: dict[Any, str]) -> list[Any]:
        """The symbol whose object the methods of ``cls`` are called on. Of several it
        is what the type alone stands for. When nothing says which, each has them, and
        so they are there twice, which is an error for whoever asks for one."""
        types = {type_of(each) for each in symbols}
        alone = cls if cls in types else types.pop()
        if len(symbols) > 1 and (cls is alone or not types):
            try:
                meaning = self.meanings.of(alone)
            except KubedError:
                meaning = None
            if meaning is not None and meaning.symbol in symbols:
                return [meaning.symbol]
        return list(symbols)

    def _one(
        self, cls: type, name: str, symbol: Any, module: str, mark: Mark
    ) -> Classifier:
        key = cls, name, symbol, module, mark
        if key not in self._made:
            made = self._made[key] = mark.make(cls, name, symbol)
            made.module, made._load = module, load_of(module)
        return self._made[key]


def _has_any(cls: Any) -> bool:
    return inspect.isclass(cls) and bool(marked(cls)) and not is_trait(cls)
