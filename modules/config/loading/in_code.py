"""Refusing a reference in a value given in code (CFG-24)."""

from __future__ import annotations

import typing
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from ..references.markers import _ref_path
from ..references.positions import _positions, _ref_kind, _RefKind
from ..references.resolver import PREFIXES
from ..references.rules import _follows, _is_reference, _setting, _text
from ..sections.items import _Item
from ..sections.keys import _key
from ..sections.section import Config
from ..sources.layers import _Layer, _source
from .resolve import _Resolved


def _held_positions(
    instance: BaseModel, loc: tuple[int | str, ...] = ()
) -> Iterable[tuple[tuple[int | str, ...], object, FieldInfo, Any]]:
    """Each position a validated model holds, at any depth: its loc, its node, its
    field and its value."""
    cls = type(instance)
    for name, info in cls.model_fields.items():
        field = (*loc, _key(cls, name, info))
        value = getattr(instance, name, None)
        for below, node, held in _positions(info.annotation, value, field):
            if _ref_kind(node) is not None:
                yield below, node, info, held
            elif isinstance(held, BaseModel):
                yield from _held_positions(held, below)


def _reference_in_code(item: _Item, value: Any, prefixes: tuple[str, ...]) -> list[str]:
    """A line for each reference in ``value``, which code gives for ``item``."""
    lines: list[str] = []
    for loc, node, held in _positions(item.info.annotation, value, item.loc):
        kind, info = _ref_kind(node), item.info
        inner = [(loc, node, info, held)] if kind is not None else ()
        if isinstance(held, BaseModel):
            inner = tuple(_held_positions(held, loc))
        for at, _node, field, text in inner:
            kind = typing.cast(_RefKind, _ref_kind(_node))
            said = _text(text) if _follows(_setting(field), kind) else None
            if said is not None and _is_reference(said, kind, prefixes):
                lines.append(f"  {_ref_path(at)} (code): {_IN_CODE}")
    return lines


_IN_CODE = (
    "a value given in code can't be a reference; write it in the config file, an env "
    "var or a flag"
)


def _references_in_code(
    loaded: Config,
    layers: Sequence[_Layer],
    resolved: _Resolved | None,
    prefixes: tuple[str, ...] = PREFIXES,
) -> list[str]:
    """A line for each value given in code, made by a ``default_factory`` or held by a
    hook's section that is a reference (CFG-24). The text sources' references are
    resolved by now, and what one read is the value, never a reference again."""
    read = frozenset() if resolved is None else resolved.read
    lines: list[str] = []
    for loc, node, info, value in _held_positions(loaded):
        kind = typing.cast(_RefKind, _ref_kind(node))
        if loc in read or not _follows(_setting(info), kind):
            continue
        text = _text(value)
        if text is not None and _is_reference(text, kind, prefixes):
            lines.append(f"  {_ref_path(loc)} ({_source(loc, layers)}): {_IN_CODE}")
    return lines
