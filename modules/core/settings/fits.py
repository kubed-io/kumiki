"""Whether the value of a setting is what somebody asks for."""

from __future__ import annotations

import typing
from typing import Any, TypeVar

from ..registry.symbols import is_union, type_of
from .secret import SecretStr


def fits(has: Any, wanted: Any) -> bool:
    """Whether what is of the type ``has`` can be handed to who wants a ``wanted``: the
    same type, or one below it. What can't be told is let be, as a protocol is."""
    has, wanted = _bare(has), _bare(wanted)
    if has == wanted or wanted in (Any, object) or isinstance(wanted, TypeVar):
        return True
    if is_union(has):
        return all(fits(each, wanted) for each in typing.get_args(has))
    if is_union(wanted):
        return any(fits(has, each) for each in typing.get_args(wanted))
    if typing.get_origin(has) is typing.Literal:
        given = typing.get_args(has)
        if typing.get_origin(wanted) is typing.Literal:
            return set(given) <= set(typing.get_args(wanted))
        return all(fits(type(each), wanted) for each in given)
    if typing.get_origin(wanted) is typing.Literal:
        return False
    if getattr(wanted, "_is_protocol", False):
        return True
    above, below = typing.get_origin(wanted) or wanted, typing.get_origin(has) or has
    try:
        if not issubclass(below, above):
            return False
    except TypeError:  # one of them is no class, as a name in quotes isn't
        return True
    parts, asked = typing.get_args(has), typing.get_args(wanted)
    return len(parts) != len(asked) or all(map(fits, parts, asked))


def _bare(kind: Any) -> Any:
    """The type under any ``Annotated``, ``NewType`` and alias around it."""
    while True:
        if hasattr(kind, "__metadata__"):
            kind = type_of(kind)
        elif hasattr(kind, "__supertype__"):
            kind = kind.__supertype__
        elif hasattr(kind, "__value__") and not isinstance(kind, type):
            kind = kind.__value__
        else:
            break
    if kind is None:
        return type(None)
    # Pydantic's own, and the one that stands for it, are the same.
    theirs = (getattr(kind, "__module__", ""), getattr(kind, "__name__", ""))
    return SecretStr if theirs == ("pydantic.types", "SecretStr") else kind
