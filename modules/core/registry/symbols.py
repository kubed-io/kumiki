"""What a thing is asked for by, a type or a type and a label, and how it is made."""

from __future__ import annotations

import inspect
import math
import sys
import types
import typing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

T = TypeVar("T")

SINGLETON, SESSION, TRANSIENT = "singleton", "session", "transient"


@dataclass(frozen=True)
class Recipe:
    factory: Any
    lifetime: str
    by: Any = None
    ttl: float = math.inf


def same(one: Recipe | None, other: Recipe | None) -> bool:
    """Whether two recipes make one thing. What a file defines is the same thing when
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


class _Asked:
    """Marks a type that is asked of a key of the config, and isn't its symbol."""


if TYPE_CHECKING:
    Property = Annotated[T, _Asked()]
else:

    class Property:
        """A top-level key of the config. Its name is the label.

        A parameter asks for one by its own name, ``description: Property[str]``, or by
        another, ``Annotated[Property[str], Label("description")]``. A type checker sees
        what is in the brackets. ``Property`` alone is every key: ``names(Property)``.
        """

        def __class_getitem__(cls, kind: Any) -> Any:
            return Annotated[kind, _Asked()]


def is_asked(annotation: Any) -> bool:
    """Whether it is a ``Property[...]``, and so needs the name of a key."""
    extras = getattr(annotation, "__metadata__", None)
    return bool(extras) and any(isinstance(extra, _Asked) for extra in extras)


def by_name(annotation: Any, name: str) -> Any:
    """``annotation`` of the parameter ``name``. A ``Property[...]`` in it gets that as
    its label, unless it has one. What may be ``None`` is so on the outside."""
    if isinstance(annotation, type):  # as most are, and every need of every call asks
        return annotation
    alone = type_of(annotation) if not is_asked(annotation) else annotation
    parts = typing.get_args(alone) if is_union(alone) else (annotation,)
    if not any(map(is_asked, parts)):
        return annotation
    name = label_of(annotation) or name
    given = []
    for each in parts:
        if is_asked(each) and label_of(each) is None:
            each = Annotated[each, Label(name)]
        given.append(each)
        if is_asked(each) and types.NoneType in _held(type_of(each)):
            given.append(None)
    return typing.Union[tuple(given)]  # noqa: UP007 - there is no other for a tuple


def asked_of(annotation: Any) -> Any:
    """The type that is asked of a key, by what ``by_name`` gives."""
    if is_asked(annotation):
        return type_of(annotation)
    (asked,) = filter(is_asked, _held(annotation))
    return typing.Union[type_of(asked), None]  # noqa: UP007 - it can be a string


def _held(annotation: Any) -> tuple[Any, ...]:
    """What a union is of. Nothing for any other type."""
    return typing.get_args(annotation) if is_union(annotation) else ()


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
    bare = Property if is_asked(annotation) else type_of(annotation)
    return bare if label is None else Annotated[bare, Label(label)]


def need_of(annotation: Any) -> tuple[Any, bool]:
    """The symbol that a parameter asks for, and whether it may be ``None`` (RULE-37).
    A union of two types is itself, since neither is what it asks for."""
    if is_asked(annotation):
        return symbol_of(annotation), False  # what ``by_name`` left here can't be None
    held = _held(type_of(annotation))
    real = [each for each in held if each is not types.NoneType]
    if len(real) != 1:
        return symbol_of(annotation), False
    (wanted,) = real
    if label_of(wanted) is None and (label := label_of(annotation)) is not None:
        wanted = Annotated[wanted, Label(label)]
    return symbol_of(wanted), True


def all_of(annotation: Any) -> Any:
    """The type that ``annotation`` asks for all of, as ``dict[str, Redis]`` does, or
    None. A mapping of a plain value, such as ``dict[str, int]``, asks for nothing."""
    if isinstance(annotation, type) or typing.get_origin(annotation) is not dict:
        return None
    name, kind = typing.get_args(annotation)
    if name is not str or is_asked(kind) or label_of(kind) is not None:
        return None
    kind = type_of(kind)
    if kind in (Property, Any) or is_union(kind):
        return None
    plain = isinstance(kind, type) and kind.__module__ == "builtins"
    return None if plain else kind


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
        if type_of(symbol_of(key)) is Property:
            return f"the config key {label!r}"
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
