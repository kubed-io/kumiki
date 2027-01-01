"""Puts an app's logging in place: one handler, to standard error (RULE-68)."""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TextIO

from ..errors import Misconfigured
from ..registry.symbols import Property, type_of
from .formats import PATTERN, Json, Text
from .key import section_of, source_of
from .loggers import LEVELS
from .masks import keep, mask_all, mask_none

if TYPE_CHECKING:
    from ..container import Container


class _ToStderr(logging.StreamHandler[TextIO]):
    """Writes to what is standard error by then: a test puts another in its place."""

    def __init__(self) -> None:
        logging.Handler.__init__(self)

    @property
    def stream(self) -> Any:  # type: ignore[override]
        return sys.stderr


class Logs:
    """The logging of this process. The last app that runs has it."""

    def __init__(self) -> None:
        self.handler = _ToStderr()
        self.up = False
        self.source: Any = None  # what the section came from
        self._taken: list[tuple[logging.Logger, logging.Handler, bool]] = []

    def set_up(self, section: Any) -> None:
        """Everything from nothing, so that a second run has nothing of the first."""
        self.undo()
        self.up = True
        self.take_off()
        root = logging.getLogger()
        level = _number(getattr(section, "level", "INFO"))
        levels = {n: _number(x) for n, x in getattr(section, "levels", {}).items()}
        # Somebody listens beside us for more, as a test does. They go on hearing it,
        # and what we write is still what the settings say.
        lower = root.level if root.handlers else logging.WARNING
        listens = lower < min(level, logging.WARNING)
        LEVELS.apply(lower if listens else level, levels)
        if listens:
            self.handler.addFilter(_From(level))
        name = getattr(section, "format", "text")
        pattern = PATTERN if name == "text" else name
        self.handler.setFormatter(Json() if name == "json" else Text(pattern))
        mask_all(self.look_at)
        root.addHandler(self.handler)

    def take_off(self) -> None:
        """Takes off what else writes to the terminal, and nothing but that."""
        if not self.up:
            return
        for logger in _loggers():
            for handler in logger.handlers[:]:
                if handler is self.handler or not _to_a_terminal(handler):
                    continue
                self._taken.append((logger, handler, logger.propagate))
                logger.removeHandler(handler)
                logger.propagate = True  # or its lines would go nowhere

    def look_at(self, name: str) -> None:
        """Before a line of the logger ``name`` is written: a library that was imported
        in the middle of a command has put up its handlers only now."""
        logger = logging.root.manager.loggerDict.get(name)
        each = logger if isinstance(logger, logging.Logger) else logging.root
        while each is not None:
            for handler in each.handlers:
                if handler is not self.handler and _to_a_terminal(handler):
                    self.take_off()
                    return
            each = each.parent  # type: ignore[assignment]

    def undo(self) -> None:
        """As it was before, but for what somebody else has changed since."""
        logging.getLogger().removeHandler(self.handler)
        self.handler.filters.clear()
        LEVELS.undo()
        for logger, handler, propagate in reversed(self._taken):
            logger.addHandler(handler)
            logger.propagate = propagate
        self._taken.clear()
        mask_none()
        self.up, self.source = False, None

    def line(self, said: str) -> str:
        """``said`` as a line of the log, for who can't wait for a handler."""
        if not self.up:
            return said
        given = {"name": "kubed.core", "msg": said, "levelname": "CRITICAL"}
        return self.handler.format(logging.makeLogRecord(given))


class _From(logging.Filter):
    """Lets through what comes from ``level`` on, or from a logger with a level that we
    gave it."""

    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        name = record.name
        while name and name not in LEVELS.was:
            name = name.rpartition(".")[0]
        return bool(name) or record.levelno >= self.level


def _number(level: str) -> int:
    """An app's own section may take any text for one."""
    found = logging.getLevelNamesMapping().get(str(level).upper())
    if found is None:
        raise Misconfigured(f"{level!r} is no level to log from")
    return found


def _loggers() -> list[logging.Logger]:
    there = list(logging.root.manager.loggerDict.values())
    return [logging.root, *(x for x in there if isinstance(x, logging.Logger))]


def _to_a_terminal(handler: logging.Handler) -> bool:
    """Whether it writes to standard output or error. Rich's has a console for that."""
    console = getattr(handler, "console", None)
    stream = getattr(handler, "stream", None) or getattr(console, "file", None)
    ours = (sys.stderr, sys.stdout, sys.__stderr__, sys.__stdout__)
    return stream is not None and any(stream is each for each in ours)


LOGS = Logs()


def set_up(container: Container, words: Sequence[str]) -> None:
    """For a run with ``words``, before the plugins are loaded: they can log too."""
    source = source_of(container)
    if source is None:
        LOGS.undo()
        return
    LOGS.set_up(section_of(container, source, words))
    LOGS.source = source


def set_up_again(container: Container, words: Sequence[str]) -> None:
    """Once they are loaded: one may have brought a section, a mark or a handler."""
    if source_of(container) is LOGS.source and LOGS.up:
        LOGS.take_off()
    else:
        set_up(container, words)
    for symbol, value in {**container.built, **container.values}.items():
        if type_of(symbol) is Property:  # read before this, or set by code
            keep(value)
    LEVELS.say_marks()
