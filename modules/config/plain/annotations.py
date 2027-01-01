"""What a type says by itself: what is in it, and how a text for it is written.

Nothing here imports pydantic, so that the line of a command can be read without it. A
type of pydantic's is known by what is loaded: nobody has one before that.
"""

from __future__ import annotations

import sys
import types
import typing
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated, Any, Literal


def _of_pydantic(*names: str) -> tuple[type, ...]:
    """Those classes of pydantic's, or none when nobody has loaded it."""
    module: Any = sys.modules.get("pydantic")
    return tuple(getattr(module, name) for name in names) if module else ()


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
    secret = _of_pydantic("Secret")
    if issubclass(origin, secret):  # Secret[T] decodes as T
        args = typing.get_args(annotation) or next(
            (
                typing.get_args(base)
                for base in getattr(origin, "__orig_bases__", ())
                if isinstance(typing.get_origin(base), type)
                and issubclass(typing.get_origin(base), secret)
            ),
            (),
        )
        return _kind(args[0]) if args else "string"
    texts = _of_pydantic("SecretStr", "SecretBytes")
    if issubclass(origin, (*texts, str, bytes, bytearray)):
        return "string"
    if issubclass(origin, (*_of_pydantic("BaseModel"), Mapping)):
        return "object"
    if issubclass(origin, (Sequence, AbstractSet)):
        return "array"
    return "string"


def _is_switch(annotation: object) -> bool:
    """Whether an annotation is a ``bool``, past ``Annotated`` and a ``None``."""
    node = _strip(annotation)
    members = _members(node) or (node,)
    return all(_strip(member) is bool for member in members)
