"""Where a reference can stand in a field's annotation, and in its value (CFG-23)."""

from __future__ import annotations

import typing
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, Secret, SecretBytes, SecretStr

from ..sections.annotations import _members, _strip
from ..sources.source import Source

# Where a reference can stand: a terminal node of a field's annotation, of one of five
# kinds by its union's members, ``None`` aside. A secret kind holds only secret types,
# a union a plain type too; the read-once ones hold ``Secret[T]`` and no ``SecretStr``
# or ``SecretBytes``, which read again (CFG-27).
_RefKind = Literal["secret", "read-once secret", "union", "read-once union", "plain"]
_SECRET_KINDS = frozenset({"secret", "read-once secret"})
# The kinds that may say a reference may be missing (CFG-28).
_REREAD_KINDS = frozenset({"secret", "union"})
# A walk's value for an annotation walked without data.
_NO_VALUE: Any = object()


def _container(origin: object) -> Literal["object", "array"] | None:
    """Whether a node the walk goes through holds values by key or by index."""
    if not isinstance(origin, type) or issubclass(
        origin, (str, bytes, bytearray, SecretStr, SecretBytes, Secret, BaseModel)
    ):
        return None
    if issubclass(origin, Mapping):
        return "object"
    if issubclass(origin, (Sequence, AbstractSet)):
        return "array"
    return None


def _is_model(node: object) -> bool:
    origin = typing.get_origin(node) or node
    return isinstance(origin, type) and issubclass(origin, BaseModel)


def _walks(node: object) -> bool:
    """Whether the walk goes into ``node``, a model or a collection, rather than
    stopping at it as a position."""
    return _is_model(node) or _container(typing.get_origin(node) or node) is not None


def _ref_kind(node: object) -> _RefKind | None:
    """The kind of position ``node`` is, by its members that aren't models or
    collections, or ``None`` for a node the walk goes into: models, entered by their
    own fields."""
    node = _strip(node)
    members = _members(node)
    members = (node,) if members is None else tuple(_strip(m) for m in members)
    holds = set()
    for member in members:
        origin = typing.get_origin(member) or member
        if _walks(member):
            continue
        if isinstance(origin, type) and issubclass(origin, (SecretStr, SecretBytes)):
            holds.add("reread")
        elif isinstance(origin, type) and issubclass(origin, Secret):
            holds.add("once")
        else:
            holds.add("plain")
    if not holds:
        return None
    if "plain" not in holds:
        return "secret" if "reread" in holds else "read-once secret"
    if "reread" in holds:
        return "union"
    return "read-once union" if "once" in holds else "plain"


class _Marker(NamedTuple):
    """A reference a text source wrote at a position that follows them, and that
    source, until the merge has settled which value stands (CFG-24)."""

    reference: str
    source: Source


def _shape(value: Any) -> Literal["object", "array"] | None:
    """Which of a union's walked members a value can take: a mapping or a model takes
    models and mappings, a list, tuple or set the other collections. A marker, a
    tuple too, is text."""
    if isinstance(value, (Mapping, BaseModel)):
        return "object"
    if isinstance(value, (list, tuple, AbstractSet)) and not isinstance(value, _Marker):
        return "array"
    return None


def _positions(
    annotation: object, value: Any = _NO_VALUE, below: tuple[int | str, ...] = ()
) -> Iterable[tuple[tuple[int | str, ...], object, Any]]:
    """Each position ``value`` reaches in ``annotation``, as its loc below the field,
    its node and the value there. A union is entered by the members the value's shape
    can take: a mapping by its models and mappings, a list by its other collections,
    anything else by the rest, which are one position. A mapping or a list that no
    such member takes reaches the rest, as a ``Secret[list[str]]`` takes a list.
    Models are yielded as one node, to be entered by each one's own fields. Without a
    value, each position of the annotation is yielded once, and each member is entered.
    """
    node = _strip(annotation)
    members = _members(node)
    if members is None:
        members = (node,)
    elif value is None:
        return
    ends = tuple(m for m in members if not _walks(_strip(m)))
    walked = [_strip(m) for m in members if _walks(_strip(m))]
    if value is not _NO_VALUE:
        shape = _shape(value)
        if shape is None:
            walked = []
        else:
            walked = [
                m
                for m in walked
                if ("object" if _is_model(m) else _container(typing.get_origin(m) or m))
                == shape
            ]
            if walked:
                ends = ()
    if ends:
        whole = len(ends) == len(members)
        yield below, node if whole else typing.Union[ends], value  # noqa: UP007
    models = tuple(m for m in walked if _is_model(m))
    if models:
        yield below, models[0] if len(models) == 1 else typing.Union[models], value  # noqa: UP007
    for member in walked:
        if not _is_model(member):
            yield from _inside(member, value, below)


def _inside(
    node: object, value: Any, below: tuple[int | str, ...]
) -> Iterable[tuple[tuple[int | str, ...], object, Any]]:
    """The positions ``value`` reaches inside a collection."""
    origin = typing.get_origin(node) or node
    args = typing.get_args(node)
    if _container(origin) == "object":
        inner = args[1] if len(args) == 2 else Any
        if value is _NO_VALUE:
            yield from _positions(inner, value, below)
        elif isinstance(value, Mapping):
            for key, item in value.items():
                yield from _positions(inner, item, (*below, key))
        return
    fixed = origin is tuple and args and args[-1] is not Ellipsis
    inners = args if fixed else (args[0] if args else Any,)
    if value is _NO_VALUE:
        for inner in inners:
            yield from _positions(inner, value, below)
    elif isinstance(value, (list, tuple, AbstractSet)):
        for i, item in enumerate(value):
            if fixed and i >= len(inners):
                break
            yield from _positions(inners[i if fixed else 0], item, (*below, i))


def _below(loc: tuple[int | str, ...]) -> str:
    """A loc below an item, as a path writes it: ``[0]`` for an index, ``.key`` for a
    key or a field."""
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in loc)
