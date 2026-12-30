"""One source's values as a layer, and which layer a value came from."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, NamedTuple

from pydantic import BaseModel

from ..sections.items import _Item
from .source import Source


class _Layer(NamedTuple):
    """One source's values, keyed as the config, and the names that set them.

    ``names`` holds a ``(loc, name)`` pair for each contribution: the file layer has
    one, at ``()``, named by its path, values in code one at ``()`` with no name, and
    the hooks one per hooked key, at ``(key,)`` with no name.
    """

    kind: str
    data: dict[str, Any]
    names: tuple[tuple[tuple[str, ...], str | None], ...]


def _holds(data: Any, loc: tuple[int | str, ...]) -> bool:
    """Whether a layer's data reaches ``loc``, or a value that isn't a mapping above it.

    A list, a scalar or a model instance holds everything below it.
    """
    node = data
    for part in loc:
        if not isinstance(node, Mapping):
            return True
        if part not in node:
            return False
        node = node[part]
    return True


def _source(loc: tuple[int | str, ...], layers: Sequence[_Layer]) -> Source:
    """Where the value at ``loc`` came from: the highest layer holding it.

    Its name is the deepest contribution whose loc is a prefix of ``loc``, else the one
    contribution below ``loc`` when there is exactly one, else ``None``. No layer
    holding ``loc`` is the default.
    """
    for layer in reversed(layers):
        if not _holds(layer.data, loc):
            continue
        above = [(at, name) for at, name in layer.names if loc[: len(at)] == at]
        if above:
            return Source(layer.kind, max(above, key=lambda c: len(c[0]))[1])
        below = [name for at, name in layer.names if at[: len(loc)] == loc]
        return Source(layer.kind, below[0] if len(below) == 1 else None)
    return Source("default")


def _blank(value: object) -> bool:
    """Whether a value means unset: ``None``, or a string of only whitespace."""
    return value is None or (isinstance(value, str) and not value.strip())


def _drop(data: Mapping[str, Any], loc: tuple[str, ...]) -> dict[str, Any]:
    """``data`` without the value at ``loc``, copying the mappings on the way down."""
    head, rest = loc[0], loc[1:]
    out = dict(data)
    if rest:
        out[head] = _drop(out[head], rest)
    else:
        del out[head]
    return out


def _check_shapes(
    items: Sequence[_Item], layers: Sequence[_Layer]
) -> tuple[list[_Layer], list[str]]:
    """The layers without a non-mapping where a model belongs, and an error line each.

    Each non-leaf item's ``loc`` is checked in every layer: a ``BaseModel`` instance
    or a mapping there is fine, and ``None`` is left to the validators. Anything else
    is dropped from that layer, so the validators don't report the path again, and
    named by its type and its layer's source. Items go depth-first, so a parent's
    error removes what its children would see.
    """
    errors: list[str] = []
    checked = list(layers)
    for item in items:
        if item.leaf or not item.loc:
            continue
        for index, layer in enumerate(checked):
            node: Any = layer.data
            for part in item.loc:
                if not isinstance(node, Mapping) or part not in node:
                    node = None
                    break
                node = node[part]
            else:
                if node is None or isinstance(node, (Mapping, BaseModel)):
                    continue
                errors.append(
                    f"  {item.path} ({_source(item.loc, [layer])}): "
                    f"must be a mapping, not a {type(node).__name__}"
                )
                checked[index] = layer._replace(data=_drop(layer.data, item.loc))
    return checked, errors


def _without(layer: _Layer, hooked: AbstractSet[str]) -> _Layer:
    """A layer without its entries under the hooked keys."""
    if not hooked:
        return layer
    return layer._replace(data={k: v for k, v in layer.data.items() if k not in hooked})
