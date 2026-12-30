"""The layer of the env vars or the flags, each value decoded as its item takes it."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Literal

from ..sections.items import _Item
from .layers import _blank, _Layer
from .merge import _merge, _nest
from .source import Source

_JSON_KIND = {"array": list, "object": dict}


def _decode(raw: Any, takes: Literal["string", "array", "object"]) -> tuple[Any, bool]:
    """A raw env var or flag value as its item takes it, and whether it decoded.

    Text is passed as it is, to pydantic's lax validation. A list, set, tuple, dict or
    model reads JSON of its kind.
    """
    if takes == "string":
        return raw, True
    try:
        value = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None, False
    return value, isinstance(value, _JSON_KIND[takes])


def _named_layer(
    kind: str, raws: Iterable[tuple[int, _Item, str, Any]]
) -> tuple[_Layer, list[str]]:
    """The layer of the env vars or the flags that were set, and their decode errors.

    ``raws`` is ``(index, item, name, raw)`` in item order. A blank value is dropped
    first. The contributions merge by the depth of their item, then in item order, so
    a name on a nested field beats one on the model field holding it.
    """
    decoded: list[tuple[int, _Item, str, Any]] = []
    errors: list[str] = []
    for index, item, name, raw in raws:
        if _blank(raw):
            continue
        value, ok = _decode(raw, item.takes)
        if not ok:
            errors.append(
                f"  {item.path} ({Source(kind, name)}): must be a JSON {item.takes}"
            )
            continue
        decoded.append((index, item, name, value))
    decoded.sort(key=lambda each: (len(each[1].loc), each[0]))
    data: dict[str, Any] = {}
    for _, item, _, value in decoded:
        data = _merge(data, _nest(item.loc, value))
    names = tuple((item.loc, name) for _, item, name, _ in decoded)
    return _Layer(kind, data, names), errors
