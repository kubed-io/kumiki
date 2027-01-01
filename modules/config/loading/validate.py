"""Validating the merged values, with each error named by its path and source."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from ..composition.compose import _Composition
from ..errors.message import _message
from ..masking.quoted import _unquoted
from ..masking.urls import _userinfo_masked
from ..plain.parts import _ways
from ..references.held import _Referenced
from ..references.markers import _under
from ..sections.items import _Item
from ..sections.paths import _path
from ..sections.section import Config
from ..sources.layers import _Layer, _source
from ..sources.source import Source
from .resolve import _Resolved


def _validate(
    composition: _Composition,
    data: Mapping[str, Any],
    layers: Sequence[_Layer],
    resolved: _Resolved | None = None,
    items: Mapping[Any, _Item] | None = None,
) -> tuple[Config | None, list[str]]:
    """The composed model validated from ``data``, or the error line of each failure.

    An error at a position a reference filled names the reference's path and the
    reference (CFG-28); one at a position whose reference failed was already said.
    With ``items``, those of a key that is read by itself, one that is missing says what
    could set it, and what its reader or a check of somebody's own says is said as it
    is, with what sets it and without the text of a secret.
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
                    + (_message(error) if items is None else _words(error, None, data))
                )
                continue
        path, source = _path(loc, composition.model), _source(loc, layers)
        if items is None:
            lines.append(f"  {path} ({source}): {_message(error)}")
        else:
            lines.append(f"  {_said(path, source, error, items.get(loc), data)}")
    return None, lines


def _said(path: str, source: Source, error: Any, item: _Item | None, data: Any) -> str:
    """One error of a key that is read by itself."""
    ways = ""
    if item is not None:
        closed = "file" in item.off
        ways = _ways(item.path, item.env, item.arg, item.word, not closed)
    if error["type"] == "missing":
        if item is None:  # in a list or a mapping, which is set whole
            return f"{path} ({source}): it is missing"
        if not ways:
            ways = "only code can set it, and has to before this is asked for"
        return f"{path} isn't set: {ways}"
    line = f"{path} ({source}): {_words(error, item, data)}"
    return f"{line}. It is set by {ways}" if ways and _is_own(error) else line


def _is_own(error: Any) -> bool:
    """Whether a check of somebody's own said it, and none of pydantic's."""
    return isinstance((error.get("ctx") or {}).get("error"), Exception)


def _words(error: Any, item: _Item | None, data: Any) -> str:
    """What is wrong. What a check of somebody's own says never has a secret in it, nor
    what was found behind a reference, which has no ``item``."""
    said = _message(error)
    if not _is_own(error):
        return said
    said = said.removeprefix("Value error, ").removeprefix("Assertion failed, ")
    if item is not None and not item.sensitive:
        return said
    return _unquoted(said, _texts(_at(data, item.loc if item else error["loc"])))


def _at(data: Any, loc: Sequence[Any]) -> Any:
    for part in loc:
        data = data.get(part) if isinstance(data, Mapping) else None
    return data


def _texts(value: Any) -> Iterator[str]:
    """Each text in ``value``, that of a secret too. None that is still behind a
    reference, which nobody has been told."""
    if isinstance(value, _Referenced):
        return
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    if isinstance(value, Mapping):
        value = [*value, *value.values()]
    if isinstance(value, (list, tuple, set, frozenset)):
        for each in value:
            yield from _texts(each)
    elif value is not None:
        yield value.decode(errors="replace") if isinstance(value, bytes) else str(value)
