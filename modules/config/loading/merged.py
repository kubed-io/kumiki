"""Merging the layers of a load over one another and over the defaults."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..composition.compose import _Composition
from ..sources.layers import _check_shapes, _Layer
from ..sources.merge import _merge, _over_defaults


def _merged(
    composition: _Composition, layers: Sequence[_Layer]
) -> tuple[dict[str, Any], list[_Layer], list[str]]:
    """The values of every layer, each over the one before, with the layers whose shape
    was right and an error line for each value whose shape wasn't."""
    checked, errors = _check_shapes(composition.items, layers)
    data: dict[str, Any] = {}
    for layer in checked:
        data = _merge(data, layer.data)
    return _over_defaults(composition.model, data), checked, errors
