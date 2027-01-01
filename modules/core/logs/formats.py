"""How a line looks: ``text``, which a pattern can shape, and ``json``."""

from __future__ import annotations

import json
import logging
import math
import time
import traceback
from collections.abc import Mapping
from typing import Any

from .masks import masked
from .told import KEPT, Told, text_of

PATTERN = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# What every record has. Whatever else is on one was given as ``extra``. Uvicorn gives
# each line a second time, with colours.
_USUAL = {*logging.makeLogRecord({}).__dict__, "message", "asctime", "taskName"}
_USUAL |= {KEPT, "color_message"}


class _Format(logging.Formatter):
    def told(self, record: logging.LogRecord) -> tuple[Told | None, str]:
        """What there is to say of the record's error, and its traceback: a bug's, and
        that of a foreseen one where its logger is at ``DEBUG``."""
        error = record.exc_info[1] if record.exc_info else None
        told = Told.of(error) if error else getattr(record, KEPT, None)
        at_debug = logging.getLogger(record.name).isEnabledFor(logging.DEBUG)
        if told and told.foreseen and not at_debug:
            return told, ""
        if error and record.exc_info:
            lines = traceback.format_exception(*record.exc_info)
            return told, "".join(lines).rstrip("\n")
        return told, record.exc_text or ""


class Text(_Format):
    """One line, with what an error says in it, and a traceback under it."""

    def __init__(self, pattern: str = PATTERN) -> None:
        super().__init__()
        self.pattern = pattern

    def format(self, record: logging.LogRecord) -> str:
        told, trace = self.told(record)
        said = record.getMessage()
        if told and told.foreseen:
            said += ": " + "; ".join(map(_short, told.errors))
        for name, value in _extras(record).items():
            said += f" {name}={_word(value)}"
        fields = _OrDash(record.__dict__)
        fields |= {"message": said, "asctime": _time(record)}
        parts = (self.pattern % fields, trace, record.stack_info)
        return _shown("\n".join(filter(None, parts)))


class Json(_Format):
    """One object, in one line."""

    def format(self, record: logging.LogRecord) -> str:
        told, trace = self.told(record)
        line: dict[str, Any] = {
            "time": _time(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if told:
            line["errors"] = [_plain(each) for each in told.errors]
        if trace:
            line["traceback"] = trace
        if record.stack_info:
            line["stack"] = record.stack_info
        for name, value in _extras(record).items():
            line[f"{name}_" if name in line else name] = value
        return json.dumps(line)


class _OrDash(dict[str, Any]):
    """Has ``-`` for what a record lacks, such as a trace's id while there is none."""

    def __missing__(self, name: str) -> str:
        return "-"


def _time(record: logging.LogRecord) -> str:
    seconds = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
    return f"{seconds}.{int(record.msecs):03d}Z"


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    given = [name for name in record.__dict__ if name not in _USUAL]
    return {name: _plain(record.__dict__[name]) for name in given}


def _plain(value: Any, depth: int = 6) -> Any:
    """``value`` as JSON can have it, masked."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if depth and isinstance(value, Mapping):
        return {masked(text_of(k)): _plain(v, depth - 1) for k, v in value.items()}
    if depth and isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(each, depth - 1) for each in value]
    return masked(text_of(value))


def _short(error: dict[str, Any]) -> str:
    """Its message, and the rest of it behind that."""
    fields = {name: _plain(value) for name, value in error.items()}
    message = text_of(fields.pop("message", ""))
    rest = [f"{k}={_word(v)}" for k, v in fields.items() if k not in ("type", "code")]
    return f"{message} ({', '.join(rest)})" if rest else message


def _word(value: Any) -> str:
    """As it is when it is one word, and else in quotes."""
    if isinstance(value, str) and value and not set(value) & set(" \t\n\r\"'=(),"):
        return value
    return json.dumps(value, ensure_ascii=False)


# Whatever moves a terminal's cursor, or ends a line in some viewer.
_CONTROLS = {
    n: f"\\x{n:02x}" for n in (*range(32), *range(127, 160)) if n not in (9, 10)
}
_CONTROLS |= {0x2028: "\\u2028", 0x2029: "\\u2029", 10: "\n  "}


def _shown(text: str) -> str:
    """With each further line set in, so that nobody can pass a text off as a line."""
    return text.translate(_CONTROLS)
