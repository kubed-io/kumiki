"""Reading a field's annotation: the types in it, and how its raw value decodes."""

from __future__ import annotations

import typing
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Json, Secret
from pydantic.fields import FieldInfo

from ..plain.annotations import _kind, _members, _parts, _strip
from .field import NoDecode, Reader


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


def _takes(info: FieldInfo) -> Literal["string", "array", "object"]:
    """How a field's raw value decodes. ``NoDecode`` anywhere on it makes it text.

    So does pydantic's ``Json``, whose validator parses the raw string itself and
    refuses one already decoded.
    """
    if (reader := _reader_of(info)) is not None and reader.read is not None:
        return "string"
    marks = (*info.metadata, *_parts(info.annotation))
    if any(m in (NoDecode, Json) or isinstance(m, (NoDecode, Json)) for m in marks):
        return "string"
    return _kind(info.annotation)


def _reader_of(info: FieldInfo) -> Reader | None:
    """The ``Reader`` that a field is marked with, which makes it one value."""
    return next((each for each in info.metadata if isinstance(each, Reader)), None)
