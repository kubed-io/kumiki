"""Validating the merged values, with each error named by its path and source."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError

from ..composition.compose import _Composition
from ..errors.message import _message
from ..masking.urls import _userinfo_masked
from ..references.markers import _under
from ..sections.paths import _path
from ..sections.section import Config
from ..sources.layers import _Layer, _source
from .resolve import _Resolved


def _validate(
    composition: _Composition,
    data: Mapping[str, Any],
    layers: Sequence[_Layer],
    resolved: _Resolved | None = None,
    where: Mapping[Any, str] = MappingProxyType({}),
) -> tuple[Config | None, list[str]]:
    """The composed model validated from ``data``, or the error line of each failure.

    An error at a position a reference filled names the reference's path and the
    reference (CFG-28); one at a position whose reference failed was already said.
    ``where`` is what to add for a setting that is missing.
    """
    try:
        return composition.model.model_validate(data), []
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
    lines: list[str] = []
    for error in errors:
        loc = tuple(error["loc"])
        if resolved is not None:
            if any(_under(loc, at) for at in resolved.failed):
                continue
            at = next((at for at in resolved.filled if _under(loc, at)), None)
            if at is not None:
                path, reference, source = resolved.filled[at]
                lines.append(
                    f"  {path} ({source}): {_userinfo_masked(reference)}: "
                    f"{_message(error)}"
                )
                continue
        lines.append(
            f"  {_path(loc, composition.model)} ({_source(loc, layers)}): "
            f"{_message(error)}"
            + (where.get(loc, "") if error["type"] == "missing" else "")
        )
    return None, lines
