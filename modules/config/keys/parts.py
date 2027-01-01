"""The ``Part`` of each item of a key."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from ..plain.parts import Part, _flag_kind, _shown
from ..sections.annotations import _reader_of
from ..sections.items import _Item


def _part_of(item: _Item, by_place: Mapping[tuple[str, ...], _Item]) -> Part:
    reader = _reader_of(item.info)
    return Part(
        item.path,
        item.info.annotation,
        item.env,
        item.arg,
        _flag_kind(item.info.annotation, as_text=bool(reader and reader.read)),
        item.info.description,
        *_default_of(item, by_place),
        item.word,
        "file" not in item.off,
        item.sensitive,
    )


def _parts_of(items: Sequence[_Item]) -> tuple[Part, ...]:
    by_place = {item.attrs: item for item in items}
    return tuple(
        _part_of(item, by_place)
        for item in items
        if any(each is not None for each in (item.env, item.arg, item.word))
    )


def _default_of(
    item: _Item, by_place: Mapping[tuple[str, ...], _Item]
) -> tuple[Any, bool]:
    """The default of ``item`` that may be shown, and whether it has none.

    One that is given for a model around it goes before its own, as in a load.
    """
    for depth in range(1, len(item.attrs) + 1):
        info = by_place[item.attrs[:depth]].info
        if (factory := info.default_factory) is not None:
            own = isinstance(factory, type) and issubclass(factory, (dict, BaseModel))
            if own and depth < len(item.attrs):
                continue  # it leaves each field as its class has it
            return None, False
        if info.is_required():
            continue
        value: Any = info.default
        for name, key in zip(item.attrs[depth:], item.loc[depth:], strict=True):
            if isinstance(value, Mapping):
                value = value.get(key)
            else:
                value = getattr(value, name, None)
        if value is not None or depth == len(item.attrs):
            return (None if item.sensitive else _shown(value)), False
    return None, True
