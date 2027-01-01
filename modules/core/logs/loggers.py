"""Which loggers write, and from what level on: what the settings say, and the marks of
whoever binds a library."""

from __future__ import annotations

import logging
from collections.abc import Mapping

log = logging.getLogger("kubed.core")

# By name, for the process, as Python's loggers are.
_QUIET: dict[str, bool] = {}  # whether DEBUG opens it too
_HELD: dict[str, int] = {}  # the level that nothing opens it below


def quiet(*names: str, at_debug: bool = False) -> None:
    """Keeps the loggers ``names`` at ``WARNING``, for a library that floods the log.
    Each opens when ``LOG_LEVELS`` names it. With ``at_debug``, as for a line for each
    request, it opens when everything is at ``DEBUG`` too."""
    for name in _checked(names):
        _QUIET[name] = at_debug and _QUIET.get(name, True)
    LEVELS.again()


def hold(*names: str, at: str = "INFO") -> None:
    """Keeps the loggers ``names``, and those below them, at the level ``at`` or above,
    whatever the settings say. It is for what prints secrets below that."""
    level = logging.getLevelNamesMapping().get(at.upper())
    if not level:
        raise ValueError(f"{at!r} is no level to hold a logger at")
    for name in _checked(names):
        _HELD[name] = max(level, _HELD.get(name, 0))
    LEVELS.again()


def _checked(names: tuple[str, ...]) -> tuple[str, ...]:
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{name!r} is no name of a logger")
    return names


class Levels:
    """The levels that are set by now, each with the one that was there before."""

    def __init__(self) -> None:
        self.was: dict[str, tuple[int, int]] = {}
        self._set: tuple[int, dict[str, int]] | None = None
        self._said: set[str] = set()

    def apply(self, level: int, levels: Mapping[str, int]) -> None:
        self._set = level, dict(levels)
        self._said.clear()
        self.again()

    def undo(self) -> None:
        """As it was, but for what somebody else has changed since."""
        self._set = None
        self._back()

    def again(self) -> None:
        """Works all of it out from nothing, as when a mark came."""
        if self._set is None:
            return
        self._back()
        level, levels = self._set
        self._put("root", level)
        for name, own in levels.items():
            self._put(name, own)
        # The ones above go first, since those below follow them.
        for name in sorted(_QUIET, key=_depth):
            if name not in levels and not (_QUIET[name] and level <= logging.DEBUG):
                above = logging.getLogger(name).getEffectiveLevel()
                self._put(name, max(logging.WARNING, above))
        for name in sorted({*_HELD, *filter(_is_held, self.was)}, key=_depth):
            least = max(at for held, at in _HELD.items() if _within(name, held))
            now = logging.getLogger(name).getEffectiveLevel()
            self._put(name, max(least, now))

    def say_marks(self) -> None:
        """Says at ``DEBUG`` which are marked, so that nobody looks for lines that can't
        come (RULE-73)."""
        if self._set is None or not log.isEnabledFor(logging.DEBUG):
            return
        levels = self._set[1]
        quiet = {n for n in _QUIET if n not in levels and not self._open(n)}
        for names, why in (
            (quiet, "quiet, until LOG_LEVELS names them"),
            (set(_HELD), "held, whatever is set"),
        ):
            if new := sorted(names - self._said):
                log.debug("these loggers are %s: %s", why, ", ".join(new))
                self._said.update(new)

    def _open(self, name: str) -> bool:
        return logging.getLogger(name).isEnabledFor(logging.DEBUG)

    def _put(self, name: str, level: int) -> None:
        logger = logging.getLogger(name)
        self.was[name] = self.was.get(name, (logger.level, 0))[0], level
        logger.setLevel(level)

    def _back(self) -> None:
        for name, (was, put) in self.was.items():
            logger = logging.getLogger(name)
            if logger.level == put:
                logger.setLevel(was)
        self.was.clear()


def _within(name: str, held: str) -> bool:
    return name == held or name.startswith(f"{held}.")


def _is_held(name: str) -> bool:
    return any(_within(name, held) for held in _HELD)


def _depth(name: str) -> int:
    return name.count(".")


LEVELS = Levels()
