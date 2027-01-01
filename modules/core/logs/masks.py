"""Secrets, written ``***`` on the way into every handler (RULE-74).

That is done where Python makes a record, since any handler, whoever adds it and
whenever, is handed what comes from there.
"""

from __future__ import annotations

import logging
import re
import threading
import traceback
from collections.abc import Callable, Iterator, Mapping
from json import dumps
from typing import Any
from urllib.parse import quote

from ..settings.held import Setting
from ..settings.walk import secrets_in
from .told import KEPT, Told, text_of

MASK = "***"
_SHORT = 8  # one that is shorter is masked as a word of its own alone


class _Known:
    """What the config knows to be secret."""

    def __init__(self) -> None:
        self.texts: set[str] = set()
        self.pattern: re.Pattern[str] | None = None
        self._lock = threading.Lock()

    def add(self, text: str) -> None:
        text = text.strip()
        # As it is, and as it is written in a repr, in JSON and in a URL.
        ways = {text, repr(text)[1:-1], dumps(text)[1:-1], quote(text, safe="")}
        if not text or ways <= self.texts:
            return
        with self._lock:
            self.texts |= ways
            longest = sorted(self.texts, key=len, reverse=True)
            self.pattern = re.compile("|".join(map(_pattern, longest)))

    def forget(self) -> None:
        self.texts.clear()
        self.pattern = None


def _pattern(text: str) -> str:
    found = re.escape(text)
    return rf"(?<!\w){found}(?!\w)" if len(text) < _SHORT else found


KNOWN = _Known()


def keep(value: Any, *, all_of_it: bool = False) -> None:
    """Takes the secrets that are in ``value``, a setting or what one is, at any depth.
    With ``all_of_it`` it is one as a whole, whatever its type is."""
    hidden: list[Any] = [value] if all_of_it else []
    if isinstance(value, Setting):
        if value._about.sensitive is not False:
            hidden += secrets_in(value.value, value._about.hidden)
        value = value.value
    for secret in hidden:
        if not hasattr(secret, "get_secret_value"):
            for each in _leaves(secret):
                KNOWN.add(str(each))
    for secret in _secrets_in(value, set()):
        held = getattr(secret, "_held", None)
        if held is not None:  # it is read each time, so each text is heard of then
            held.told = KNOWN.add
            continue
        text = secret.get_secret_value()
        if isinstance(text, (bytes, bytearray)):
            text = text.decode(errors="replace")
        for each in _leaves(text):
            KNOWN.add(str(each))


def _secrets_in(value: Any, seen: set[int]) -> Iterator[Any]:
    if value is None or isinstance(value, (str, bytes, int, float)):
        return
    if id(value) in seen:
        return
    seen.add(id(value))
    if hasattr(type(value), "get_secret_value"):
        yield value
    else:
        for each in _parts(value):
            yield from _secrets_in(each, seen)


def _parts(value: Any) -> Iterator[Any]:
    if isinstance(value, Mapping):
        yield from value
        yield from value.values()
    elif isinstance(value, (list, tuple, set, frozenset)):
        yield from value
    else:  # a model, or a dataclass
        yield from getattr(value, "__dict__", {}).values()
        yield from (getattr(value, "__pydantic_extra__", None) or {}).values()


def _leaves(value: Any) -> Iterator[Any]:
    """The texts of a secret that holds more than one."""
    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        for each in value.values() if isinstance(value, Mapping) else value:
            yield from _leaves(each)
    elif value is not None and not isinstance(value, bool):
        yield value


def masked(text: str) -> str:
    """``text`` without what the config knows to be secret, and without what looks like
    a password in a URL."""
    if not text:
        return text
    if (pattern := KNOWN.pattern) is not None:
        text = pattern.sub(MASK, text)
    # Here, as most commands log nothing. It doesn't load pydantic.
    from kubed.config.masking.urls import _userinfo_masked

    return _userinfo_masked(text)


def _masked_in(value: Any, depth: int = 4) -> Any:
    """``value`` with each text in it masked. What is no text and holds none that can be
    seen stays as it is."""
    if isinstance(value, str):
        return masked(value)
    if depth and type(value) in (list, tuple):
        return type(value)(_masked_in(each, depth - 1) for each in value)
    if depth and type(value) is dict:
        return {k: _masked_in(each, depth - 1) for k, each in value.items()}
    return value


class _Fields(dict[str, Any]):
    """A record's attributes. Python puts what is given as ``extra`` into them one by
    one, and only after the record was made."""

    def __setitem__(self, name: str, value: Any) -> None:
        super().__setitem__(name, _masked_in(value))


def mask(record: logging.LogRecord) -> logging.LogRecord:
    try:
        said = record.getMessage()
    except Exception as error:  # noqa: BLE001 - a handler would print all of it, bare
        said = f"{text_of(record.msg)} {text_of(record.args)} ({text_of(error)})"
        record.msg, record.args = masked(said), None
    else:
        if (hidden := masked(said)) != said:
            record.msg, record.args = hidden, None
    if record.exc_info and record.exc_info[1] is not None:
        text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
        if (hidden := masked(text)) != text:
            # No handler can write the error itself now. Ours has what it needs.
            told = Told.of(record.exc_info[1])
            setattr(record, KEPT, told._replace(errors=_masked_in(told.errors)))
            record.exc_text, record.exc_info = hidden, None
    if record.stack_info:
        record.stack_info = masked(record.stack_info)
    record.__dict__ = _Fields(record.__dict__)
    return record


# What is told the logger of each record first, while records are masked.
_TOLD: list[Callable[[str], None]] = []


def mask_all(first: Callable[[str], None]) -> None:
    """Has every record made from here on masked, and ``first`` told of its logger,
    before any handler has the record."""
    KNOWN.forget()
    _TOLD[:] = [first]
    make = logging.getLogRecordFactory()
    # Others may have put theirs around ours by now, or in its place.
    if isinstance(make("", 0, "", 0, "", (), None).__dict__, _Fields):
        return

    def masking(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = make(*args, **kwargs)
        if not _TOLD:
            return record
        for told in _TOLD:
            told(record.name)
        return mask(record)

    logging.setLogRecordFactory(masking)


def mask_none() -> None:
    """Leaves them be. What made them stays, since others may have put theirs around
    it."""
    KNOWN.forget()
    _TOLD.clear()
