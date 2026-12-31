"""What a thing is asked for by, a type or a type and a label, and how it is made."""

from __future__ import annotations

import inspect
import math
import sys
import types
import typing
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar

T = TypeVar("T")

SINGLETON, SESSION, TRANSIENT = "singleton", "session", "transient"


@dataclass(frozen=True)
class Recipe:
    factory: Any
    lifetime: str
    by: Any = None
    ttl: float = math.inf


def same(one: Recipe | None, other: Recipe | None) -> bool:
    """Whether two recipes make one thing. What a module defines is the same thing when
    a reload registers it again."""
    if one == other:
        return True
    names = [
        (getattr(f, "__module__", None), getattr(f, "__qualname__", "<none>"))
        for f in (recipe.factory if recipe else None for recipe in (one, other))
    ]
    return names[0] == names[1] and "<" not in names[0][1]


@dataclass(frozen=True)
class Label:
    """Tells one of a type from another: ``Annotated[Redis, Label("cache")]``.

    A class of ours, because FastMCP reads a bare string there as a description.
    """

    name: str


class _Host:
    """Marks the parameter of a trait that is handed its host."""


Host = Annotated[T, _Host()]


def is_host(annotation: Any) -> bool:
    extras = getattr(annotation, "__metadata__", ())
    return any(isinstance(extra, _Host) for extra in extras)


def symbol_of(annotation: Any) -> Any:
    """What an annotation asks for: its type, with its label when it has one. Whatever
    else ``Annotated`` holds is left out, so one symbol is always one key."""
    if not hasattr(annotation, "__metadata__"):
        return annotation
    label = label_of(annotation)
    bare = type_of(annotation)
    return bare if label is None else Annotated[bare, Label(label)]


def need_of(annotation: Any) -> tuple[Any, bool]:
    """The symbol that a parameter asks for, and whether it may be ``None`` (RULE-37).
    A union of two types is itself, since neither is what it asks for."""
    held = typing.get_args(type_of(annotation)) if is_union(type_of(annotation)) else ()
    real = [each for each in held if each is not types.NoneType]
    if len(real) != 1:
        return symbol_of(annotation), False
    (wanted,) = real
    if label_of(wanted) is None and (label := label_of(annotation)) is not None:
        wanted = Annotated[wanted, Label(label)]
    return symbol_of(wanted), True


def is_union(annotation: Any) -> bool:
    return typing.get_origin(annotation) in (typing.Union, types.UnionType)


def type_of(symbol: Any) -> Any:
    return symbol.__origin__ if hasattr(symbol, "__metadata__") else symbol


def label_of(symbol: Any) -> str | None:
    for extra in getattr(symbol, "__metadata__", ()):
        if isinstance(extra, Label):
            return extra.name
    return None


def name_of(key: Any) -> str:
    if (label := label_of(key)) is not None:
        return f"{name_of(type_of(key))} labelled {label!r}"
    if typing.get_origin(key) is not None:  # a subscripted key names its argument too
        return repr(key)
    return getattr(key, "__qualname__", None) or repr(key)


def place_of(made: Any) -> str:
    """Where a class or a function is defined, for a message."""
    if not hasattr(made, "__qualname__"):  # a partial, or an object that is callable
        return repr(made)
    module = made.__module__
    code = getattr(inspect.unwrap(made), "__code__", None)
    file = getattr(sys.modules.get(module), "__file__", None)
    line = getattr(made, "__firstlineno__", None)  # a class has it from 3.13
    if code is not None:
        file, line = code.co_filename, code.co_firstlineno
    where = f"{file}:{line}" if file and line else file
    return f"{module}.{name_of(made)}" + (f" ({where})" if where else "")
