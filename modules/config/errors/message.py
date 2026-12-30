"""The text of one validation error, which never carries the input."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# Error types whose pydantic text can carry the input, and the fixed text said instead.
_FIXED_MESSAGES = {
    "union_tag_invalid": "the tag isn't one of the expected values",
    "zoneinfo_str": "invalid timezone",
    "byte_size_unit": "could not interpret the byte unit",
    "timezone_offset": "the timezone offset isn't the expected one",
    "bytes_invalid_encoding": "the data isn't valid in the expected encoding",
}
# A server's own validator raises these with its exception in ``ctx["error"]``.
# Pydantic's own checks use ``value_error`` too, with a string detail, so the context
# decides.
_OWN_WORDS = frozenset({"value_error", "assertion_error"})


def _message(error: Mapping[str, Any]) -> str:
    """The text for one validation error, never carrying the input.

    Pydantic's text is kept when it comes from the schema alone. The ones that append
    what went wrong with the input (``*_parsing``, ``json_invalid``, ``import_error``)
    are cut at their first ``, `` or ``: ``, which always comes before the detail, and a
    few others are replaced by a fixed text.
    """
    kind = error["type"]
    ctx = error.get("ctx") or {}
    if kind in _OWN_WORDS and isinstance(ctx.get("error"), Exception):
        return error["msg"]
    if kind in _FIXED_MESSAGES:
        return _FIXED_MESSAGES[kind]
    msg = error["msg"]
    if "error" in ctx or "reason" in ctx:
        cuts = [i for i in (msg.find(", "), msg.find(": ")) if i >= 0]
        return msg[: min(cuts)] if cuts else msg
    return msg
