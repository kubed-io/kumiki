"""``Setting``: one value that a key is made of, and what there is to say of it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel

from ..masking.urls import _userinfo_masked
from ..sections.annotations import _is_switch
from ..sections.items import _Item


class Setting(NamedTuple):
    """One value that a key is made of, and the names that set it.

    ``path`` is its place in the config, such as ``redis.url``, and ``type`` what it is
    there. ``env`` or ``arg`` is ``None`` when it has none, and ``kind`` says how its
    flag is written, as a ``Flag``'s does. ``default`` is for a person to read: it is
    ``None`` when it could show a secret or is only made when the key is read, and a
    URL in it has no credentials. ``required`` is one that has none at all. ``word`` is
    the number of the word on the line that sets it, in place of a flag, and ``file``
    whether the config file can.
    """

    path: str
    type: Any
    env: str | None
    arg: str | None
    kind: Literal["value", "switch", "repeated"]
    doc: str | None
    default: Any = None
    required: bool = False
    word: int | None = None
    file: bool = True


def _settings_of(items: Sequence[_Item]) -> tuple[Setting, ...]:
    by_place = {item.attrs: item for item in items}
    return tuple(
        Setting(
            item.path,
            item.info.annotation,
            item.env,
            item.arg,
            _flag_kind(item),
            item.info.description,
            *_default_of(item, by_place),
            item.word,
            "file" not in item.off,
        )
        for item in items
        if any(each is not None for each in (item.env, item.arg, item.word))
    )


def _flag_kind(item: _Item) -> Literal["value", "switch", "repeated"]:
    if item.takes == "array":
        return "repeated"
    return "switch" if _is_switch(item.info.annotation) else "value"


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


def _shown(value: Any) -> Any:
    """``value``, or ``None`` when it holds an object, which may have a secret in it."""
    if isinstance(value, str):
        masked = _userinfo_masked(value)
        return value if masked == value else masked  # an enum stays one
    if isinstance(value, (BaseModel, Mapping)):
        return None
    if isinstance(value, (list, tuple, set, frozenset)):
        shown = [_shown(each) for each in value]
        return None if None in shown else type(value)(shown)
    return value
