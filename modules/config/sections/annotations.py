"""Reading a field's annotation: the types in it, and how its raw value decodes."""

from __future__ import annotations

import types
import typing
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated, Literal

from pydantic import BaseModel, Json, Secret, SecretBytes, SecretStr
from pydantic.fields import FieldInfo

from .field import NoDecode


def _parts(annotation: object) -> Iterable[object]:
    """Every node of an annotation: itself, then the arguments of its generics.

    A NewType and a type alias are followed to what they name, and a subscripted alias
    to its arguments too. ``Annotated`` metadata, such as a nested ``FieldInfo``, is a
    node too.
    """
    if hasattr(annotation, "__supertype__"):  # a NewType
        yield from _parts(annotation.__supertype__)
        return
    if hasattr(annotation, "__value__") and not isinstance(annotation, type):
        # A TypeAliasType, or one subscripted, as Many[Login]: its body holds a
        # TypeVar where the subscript holds the type, so both are followed.
        yield from _parts(annotation.__value__)
        for arg in typing.get_args(annotation):
            yield from _parts(arg)
        return
    yield annotation
    for arg in typing.get_args(annotation):
        yield from _parts(arg)


def _models_in(annotation: object) -> Iterable[type]:
    """The classes an annotation reaches: itself, and the arguments of its generics."""
    return (part for part in _parts(annotation) if isinstance(part, type))


def _is_typed_dict(cls: object) -> bool:
    """Whether ``cls`` is a TypedDict, from ``typing`` or from ``typing_extensions``.

    Before Python 3.12 ``typing.is_typeddict`` doesn't know the latter's classes, so
    the check is structural: a ``dict`` subclass that carries the TypedDict key sets.
    """
    return typing.is_typeddict(cls) or (
        isinstance(cls, type)
        and issubclass(cls, dict)
        and hasattr(cls, "__required_keys__")
        and hasattr(cls, "__optional_keys__")
    )


def _strip(annotation: object) -> object:
    """The annotation under any ``Annotated``, NewType and type alias wrapping it."""
    while True:
        if typing.get_origin(annotation) is Annotated:
            annotation = typing.get_args(annotation)[0]
        elif hasattr(annotation, "__supertype__"):
            annotation = annotation.__supertype__
        elif hasattr(annotation, "__value__") and not isinstance(annotation, type):
            annotation = annotation.__value__
        else:
            return annotation


def _members(annotation: object) -> tuple[object, ...] | None:
    """A union's members other than ``None``, or ``None`` when it isn't a union."""
    if typing.get_origin(annotation) not in (typing.Union, types.UnionType):
        return None
    return tuple(m for m in typing.get_args(annotation) if m is not type(None))


def _model_typed(annotation: object) -> type[BaseModel] | None:
    """The one model class a field holds, past ``Annotated`` and a ``None``, or None.

    A union of several models, a list, dict or tuple of models and a secret aren't
    model-typed.
    """
    annotation = _strip(annotation)
    members = _members(annotation)
    if members is not None:
        if len(members) != 1:
            return None
        annotation = _strip(members[0])
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _kind(annotation: object) -> Literal["string", "array", "object"]:
    """How a raw value for ``annotation`` decodes: as text, a JSON array or object."""
    annotation = _strip(annotation)
    members = _members(annotation)
    if members is not None:
        kinds = {_kind(m) for m in members}
        return kinds.pop() if len(kinds) == 1 else "string"
    origin = typing.get_origin(annotation) or annotation
    if not isinstance(origin, type):
        return "string"
    if issubclass(origin, Secret):  # Secret[T] decodes as T
        args = typing.get_args(annotation) or next(
            (
                typing.get_args(base)
                for base in getattr(origin, "__orig_bases__", ())
                if isinstance(typing.get_origin(base), type)
                and issubclass(typing.get_origin(base), Secret)
            ),
            (),
        )
        return _kind(args[0]) if args else "string"
    if issubclass(origin, (SecretStr, SecretBytes, str, bytes, bytearray)):
        return "string"
    if issubclass(origin, (BaseModel, Mapping)):
        return "object"
    if issubclass(origin, (Sequence, AbstractSet)):
        return "array"
    return "string"


def _each_kind(
    annotation: object, count: int
) -> list[Literal["string", "array", "object"]]:
    """How each of ``count`` raw elements of an array-typed ``annotation`` decodes."""
    node = _strip(annotation)
    members = _members(node)
    if members:  # they all decode as an array, or the whole wouldn't
        node = _strip(members[0])
    if typing.get_origin(node) is Secret:
        node = _strip(typing.get_args(node)[0])
    args = typing.get_args(node)
    if typing.get_origin(node) is tuple and args and args[-1] is not Ellipsis:
        kinds = [_kind(arg) for arg in args[:count]]
        return [*kinds, *["string"] * (count - len(kinds))]
    return [_kind(args[0]) if args else "string"] * count


def _is_switch(annotation: object) -> bool:
    """Whether an annotation is a ``bool``, past ``Annotated`` and a ``None``."""
    node = _strip(annotation)
    members = _members(node) or (node,)
    return all(_strip(member) is bool for member in members)


def _takes(info: FieldInfo) -> Literal["string", "array", "object"]:
    """How a field's raw value decodes. ``NoDecode`` anywhere on it makes it text.

    So does pydantic's ``Json``, whose validator parses the raw string itself and
    refuses one already decoded.
    """
    marks = (*info.metadata, *_parts(info.annotation))
    if any(m in (NoDecode, Json) or isinstance(m, (NoDecode, Json)) for m in marks):
        return "string"
    return _kind(info.annotation)
