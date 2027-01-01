"""What a line has of an error: its own fields when it was foreseen, and its traceback
when it is a bug."""

from __future__ import annotations

from typing import Any, NamedTuple

from ..errors import KubedError, known

KEPT = "_kubed_told"  # on a record whose error had a secret in it


def text_of(value: Any) -> str:
    """``str(value)``, whatever its own methods do."""
    try:
        return str(value)
    except Exception:  # noqa: BLE001 - a line in the log is no place to fail
        return f"<{type(value).__name__}>"


class Told(NamedTuple):
    foreseen: bool
    errors: list[dict[str, Any]]

    @classmethod
    def of(cls, error: BaseException) -> Told:
        if foreseen := known(error):
            return cls(True, [_fields_of(each) for each in foreseen])
        name = type(error).__name__
        return cls(False, [{"type": name, "message": text_of(error)}])


def _fields_of(error: KubedError) -> dict[str, Any]:
    try:
        return error.log_fields()
    except Exception as wrong:  # noqa: BLE001 - the error matters more than its fields
        name = type(error).__name__
        why = f"its log_fields failed: {type(wrong).__name__}"
        return {"type": name, "message": text_of(error), "detail": why}
