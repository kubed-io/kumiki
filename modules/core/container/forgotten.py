"""Which class of the app has a method that a decorator is on, and is in no container.

A trait and a base that others extend have such methods too, for the classes that use
them. So a class counts only when nobody uses it, and when all that could is imported.
"""

from __future__ import annotations

import inspect
import sys
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from ..registry import registry
from ..registry.marks import marked
from ..registry.registry import read_of
from ..registry.running import Command
from ..registry.symbols import name_of, place_of, type_of
from ..registry.traits import is_trait

if TYPE_CHECKING:
    from .meanings import Meanings


def forgotten(meanings: Meanings) -> str:
    """What is to be written above which class, or nothing."""
    named = meanings.named.get(Command)
    if named is None or any(not each.loaded for each in named.names):
        return ""
    made = [*registry.CLASSIFIERS, *meanings._brought, *named.loaded]
    there: list[Any] = [type(each) for each in meanings.values.values()]
    for symbol, recipe in meanings.recipes.items():
        there += type_of(symbol), recipe.factory
    for each in made:
        there += each.made, getattr(each, "owner", None), type_of(read_of(each))
    have = {_at(each) for each in there if inspect.isclass(each)}
    found: dict[tuple[str, str], str] = {}
    for cls in _with_methods():
        family = list(_family(cls))
        if any(_at(each) in have or is_trait(each, unread=True) for each in family):
            continue
        for each in family:
            if type.__subclasses__(each) or not meanings.of_the_app(each.__module__):
                continue
            if inspect.isabstract(each) or getattr(each, "_is_protocol", False):
                continue
            for name, mark in marked(each)[:1]:
                found[_at(each)] = (
                    f"{place_of(getattr(each, name))} is no {name_of(mark.kind)} yet, "
                    f"since nothing puts {each.__qualname__} in the container: write "
                    "@service above the class"
                )
    return ". ".join(found.values())


def _with_methods() -> Iterator[type]:
    for method in registry.MARKED:
        cls: Any = sys.modules.get(method.module) if method.live else None
        for part in method.function.__qualname__.split(".")[:-1]:
            cls = getattr(cls, part, None)
        if inspect.isclass(cls):
            yield cls


def _family(cls: type) -> Iterator[type]:
    """``cls`` and all that extends it."""
    yield cls
    for each in type.__subclasses__(cls):
        yield from _family(each)


def _at(cls: type) -> tuple[str, str]:
    """``@dataclass(slots=True)`` makes another class of the one that it is given."""
    return cls.__module__, cls.__qualname__
