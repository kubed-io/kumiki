"""What a thing is asked for by, a type or a type and a label, and how it is made."""

from __future__ import annotations

import inspect
import math
import sys
import types
import typing
from dataclasses import dataclass
from fnmatch import fnmatchcase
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


class _TheContainer:
    """What a factory of the core's own asks for its container by."""


THE_CONTAINER = _TheContainer


def is_asked(annotation: Any) -> bool:
    """Whether its type says, by ``__kubed_called__``, that one of it is only ever asked
    for by its name. ``Setting[...]`` is such a type: what is in the brackets is that of
    its ``value``."""
    bare = type_of(annotation)
    return hasattr(typing.get_origin(bare) or bare, "__kubed_called__")


def held_by(thing: Any) -> Any:
    """``thing``, or its value when it holds one, as a ``Setting`` does."""
    return thing.value if is_asked(type(thing)) else thing


def by_name(annotation: Any, name: str) -> Any:
    """``annotation`` of the parameter ``name``. A ``Setting[...]`` in it gets that as
    its label, unless it has one, and so does a class that says how its are called, as
    ``Command`` does."""
    if isinstance(annotation, type):
        # As most are, and every need of every call asks.
        called = getattr(annotation, "__kubed_label__", None)
        return Annotated[annotation, Label(called(name))] if called else annotation
    alone = type_of(annotation) if not is_asked(annotation) else annotation
    parts = typing.get_args(alone) if is_union(alone) else (annotation,)
    if not any(map(is_asked, parts)):
        return annotation
    name = label_of(annotation) or name
    given = [
        Annotated[each, Label(name)]
        if is_asked(each) and label_of(each) is None
        else each
        for each in parts
    ]
    return typing.Union[tuple(given)]  # noqa: UP007 - there is no other for a tuple


def asked_of(annotation: Any) -> Any:
    """The type that is asked of a value, by what ``by_name`` gives."""
    asked = next(filter(is_asked, (annotation, *_held(annotation))))
    return next(iter(typing.get_args(type_of(asked))), Any)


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
        origin = typing.get_origin(annotation)
        return origin if origin is not None and is_asked(origin) else annotation
    label, bare = label_of(annotation), type_of(annotation)
    if is_asked(annotation):
        bare = typing.get_origin(bare) or bare
    return bare if label is None else Annotated[bare, Label(label)]


def need_of(annotation: Any) -> tuple[Any, bool]:
    """The symbol that a parameter asks for, and whether it may be ``None`` (RULE-37).
    A union of two types is itself, since neither is what it asks for."""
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
    if kind is Any or is_union(kind):
        return None
    plain = isinstance(kind, type) and kind.__module__ == "builtins"
    return None if plain else kind


def is_union(annotation: Any) -> bool:
    return typing.get_origin(annotation) in (typing.Union, types.UnionType)


def type_of(symbol: Any) -> Any:
    return symbol.__origin__ if hasattr(symbol, "__metadata__") else symbol


def bare_of(kind: Any) -> Any:
    """The type under any ``Annotated``, ``NewType`` and alias around it."""
    while True:
        if hasattr(kind, "__metadata__"):
            kind = type_of(kind)
        elif hasattr(kind, "__supertype__"):
            kind = kind.__supertype__
        elif hasattr(kind, "__value__") and not isinstance(kind, type):
            kind = kind.__value__
        else:
            return type(None) if kind is None else kind


def label_of(symbol: Any) -> str | None:
    for extra in getattr(symbol, "__metadata__", ()):
        if isinstance(extra, Label):
            return extra.name
    return None


def fits(asked: str | None, label: str | None, file: str = "") -> bool:
    """Whether ``asked`` is for ``label``: it is the same, or a ``*`` in it stands for
    the rest. Of two that have one name, the ``file`` before it says which, as in
    ``order:placed:shop.mail``."""
    if not asked or not label:
        return False
    at, _, name = label.rpartition(":")
    both = label, f"{at}:{file}.{name}"
    return asked in both or ("*" in asked and any(fnmatchcase(e, asked) for e in both))


def name_of(key: Any) -> str:
    if (label := label_of(key)) is not None:
        if is_asked(key):
            bare = type_of(key)
            return f"{(typing.get_origin(bare) or bare).__kubed_called__} {label!r}"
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
