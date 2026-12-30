"""The values given in code: a mapping, or section instances."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel

from ..composition.compose import _Composition, _where


def _bad_values(what: str) -> TypeError:
    return TypeError(
        f"config= takes a mapping or section instances, got {what}; "
        "classes go in sections="
    )


def _spread(
    items: Iterable[Any],
    held: dict[str | None, type[BaseModel]],
    replaced: dict[str | None, tuple[type[BaseModel], ...]],
) -> dict[str, Any]:
    """Turn section instances into one mapping, each under the key it belongs to."""
    data: dict[str, Any] = {}
    seen: set[str | None] = set()
    for item in items:
        if isinstance(item, type):
            raise _bad_values(f"the class {item.__qualname__}")
        if not isinstance(item, BaseModel):
            raise _bad_values(f"an instance of {type(item).__qualname__}")
        kind = type(item)
        exact = [key for key, cls in held.items() if cls is kind]
        matches = exact or [key for key, cls in held.items() if isinstance(item, cls)]
        # The most derived winning class takes an instance several of them match.
        matches.sort(key=lambda key: len(held[key].__mro__), reverse=True)
        if not matches:
            for key, losers in replaced.items():
                if isinstance(item, losers):
                    raise TypeError(
                        f"{kind.__qualname__} lost {_where(key)} to "
                        f"{held[key].__qualname__}: give an instance of "
                        f"{held[key].__qualname__}"
                    )
            raise _bad_values(
                f"an instance of {kind.__qualname__}, which isn't registered"
            )
        key = matches[0]
        if key in seen:
            raise ValueError(f"Two instances were given for {_where(key)}")
        seen.add(key)
        if key is None:
            data.update({name: getattr(item, name) for name in kind.model_fields})
        else:
            data[key] = item
    return data


def _given(
    composition: _Composition,
    values: Mapping[str, Any] | BaseModel | Iterable[BaseModel],
) -> dict[str, Any]:
    """Values given in code as one mapping: as given, or section instances spread."""
    if isinstance(values, BaseModel):
        return _spread([values], composition.held, composition.replaced)
    if isinstance(values, Mapping):
        return dict(values)
    if isinstance(values, type):
        raise _bad_values(f"the class {values.__qualname__}")
    if isinstance(values, (str, bytes)):
        raise _bad_values(f"an instance of {type(values).__qualname__}")
    if isinstance(values, Iterable):
        return _spread(values, composition.held, composition.replaced)
    raise _bad_values(f"an instance of {type(values).__qualname__}")
