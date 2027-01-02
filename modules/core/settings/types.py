"""What a type says by itself: what it is a union of, and what is in it."""

from __future__ import annotations

import types
import typing
from collections.abc import Iterator
from typing import Any

from ..registry.symbols import is_union


def members(kind: Any) -> tuple[Any, ...] | None:
    """What a union is of beside ``None``, or ``None`` when it isn't one."""
    if not is_union(kind):
        return None
    return tuple(e for e in typing.get_args(kind) if e is not types.NoneType)


def nodes(kind: Any) -> Iterator[Any]:
    """``kind`` and every type in it. A ``NewType`` and an alias are what they name."""
    if hasattr(kind, "__supertype__"):
        yield from nodes(kind.__supertype__)
        return
    if hasattr(kind, "__value__") and not isinstance(kind, type):
        yield from nodes(kind.__value__)
    else:
        yield kind
    for each in typing.get_args(kind):
        yield from nodes(each)
