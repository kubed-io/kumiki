"""The references a text source wrote, each marked until the sources have merged."""

from __future__ import annotations

import typing
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from ..sections.annotations import _members, _strip
from ..sections.keys import _accepts, _key
from ..sources.layers import _Layer, _source
from .positions import _below, _container, _Marker, _positions, _ref_kind, _RefKind
from .resolver import PREFIXES
from .rules import _follows, _is_reference, _setting


class _Position(NamedTuple):
    """A position a text source's data reaches in the composed model: its loc in the
    data, its loc by each field's key, as the items and paths have it (CFG-13), the
    pattern of pydantic's error locs at it, the length of its field's loc, its node,
    its kind, its field and its value. ``mixed`` says the models of a union reach it by
    different rules (CFG-23)."""

    loc: tuple[int | str, ...]
    keyed: tuple[int | str, ...]
    pattern: tuple[Any, ...]
    depth: int
    node: object
    kind: _RefKind
    info: FieldInfo
    value: Any
    mixed: bool = False


def _reach(
    node: object,
    data: Any,
    loc: tuple[int | str, ...],
    keyed: tuple[int | str, ...],
    pattern: tuple[Any, ...],
) -> Iterable[_Position]:
    """Each position the mappings in ``data`` reach in a model, or in each model of a
    union, at any depth."""
    if not isinstance(data, Mapping):
        return
    for member in _members(node) or (node,):
        model = typing.get_origin(member) or member
        for name, info in model.model_fields.items():
            for key in _accepts(model, name, info):
                if key not in data:
                    continue
                field, at = (*loc, key), (*keyed, _key(model, name, info))
                for below, inner, value in _positions(info.annotation, data[key]):
                    here, there = (*field, *below), (*at, *below)
                    kind = _ref_kind(inner)
                    shown = (
                        *pattern,
                        key,
                        *_tagged(info.annotation, below, last=kind is None),
                    )
                    if kind is None:
                        yield from _reach(inner, value, here, there, shown)
                    else:
                        yield _Position(
                            here, there, shown, len(field), inner, kind, info, value
                        )


# Where pydantic's error loc names a union's member, in a position's pattern.
_TAG: Any = object()


def _tagged(
    annotation: object, below: tuple[int | str, ...], *, last: bool
) -> tuple[Any, ...]:
    """``below``, a loc under a field of ``annotation``, as a pattern of pydantic's
    error locs: with ``_TAG`` after each union of several members it goes through, and
    at its end when ``last`` and the node there is one."""
    pattern: list[Any] = []
    node = _strip(annotation)
    for part in below:
        members = _members(node)
        if members is not None:
            if len(members) > 1:
                pattern.append(_TAG)
            shape = "array" if isinstance(part, int) else "object"
            node = next(
                (
                    _strip(m)
                    for m in members
                    if _container(typing.get_origin(_strip(m)) or _strip(m)) == shape
                ),
                Any,
            )
        pattern.append(part)
        args = typing.get_args(node)
        fixed = typing.get_origin(node) is tuple and args and args[-1] is not Ellipsis
        if _container(typing.get_origin(node) or node) == "object":
            node = _strip(args[1]) if len(args) == 2 else Any
        elif fixed and isinstance(part, int):
            node = _strip(args[part]) if part < len(args) else Any
        else:
            node = _strip(args[0]) if args else Any
    members = _members(node)
    if last and members is not None and len(members) > 1:
        pattern.append(_TAG)
    return tuple(pattern)


def _under(loc: tuple[int | str, ...], pattern: tuple[Any, ...]) -> bool:
    """Whether a pydantic error loc is at or below a position's pattern."""
    return len(loc) >= len(pattern) and all(
        p is _TAG or p == part for p, part in zip(pattern, loc, strict=False)
    )


def _model_positions(model: type[BaseModel], data: Any) -> Iterable[_Position]:
    """Each position the mappings in ``data`` reach in ``model``'s fields, at any
    depth, once. Where the models of a union reach one by rules that differ in its
    kind or whether it follows, it is the first that follows, ``mixed``."""
    found: dict[tuple[int | str, ...], list[_Position]] = {}
    for position in _reach(model, data, (), (), ()):
        found.setdefault(position.loc, []).append(position)
    for each in found.values():
        rules = {(p.kind, _follows(_setting(p.info), p.kind)) for p in each}
        following = [p for p in each if _follows(_setting(p.info), p.kind)]
        if len(rules) > 1 and following:
            yield following[0]._replace(mixed=True)
        else:
            yield each[0]


def _with(data: Any, loc: tuple[int | str, ...], value: Any) -> Any:
    """``data`` with ``value`` at ``loc``, copying each mapping and list on the way."""
    if not loc:
        return value
    head, rest = loc[0], loc[1:]
    if isinstance(data, Mapping):
        return {**data, head: _with(data[head], rest, value)}
    items = list(data)
    items[typing.cast(int, head)] = _with(items[typing.cast(int, head)], rest, value)
    return items


def _spot(
    model: type[BaseModel], layer: _Layer, prefixes: tuple[str, ...] = PREFIXES
) -> _Layer:
    """A text source's layer with each reference at a following position replaced by
    a marker. On a position that holds only secrets, any scheme is one, to be refused
    unless a connection answers it (CFG-25)."""
    data: Any = layer.data
    for at in _model_positions(model, layer.data):
        if (
            isinstance(at.value, str)
            and _follows(_setting(at.info), at.kind)
            and _is_reference(at.value, at.kind, prefixes)
        ):
            data = _with(data, at.loc, _Marker(at.value, _source(at.loc, [layer])))
    return layer._replace(data=data)


def _ref_path(loc: tuple[int | str, ...]) -> str:
    """A reference's path, to the index or key below its item (CFG-13)."""
    return f"{loc[0]}{_below(loc[1:])}"
