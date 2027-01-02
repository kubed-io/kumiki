"""The errors that somebody foresaw. Whatever else is raised is a bug.

An app and a module extend a kind, and raise and catch it as any other error. Nothing is
registered. Each edge has a table of its own, from a kind to its answer.
"""

from __future__ import annotations

import logging
import traceback
from typing import Any, ClassVar, Self

__all__ = [
    "Conflict",
    "Denied",
    "Invalid",
    "KubedError",
    "NotFound",
    "SetupError",
    "Unavailable",
    "known",
]


class KubedError(Exception):
    """An error that was foreseen.

    ``message`` is for whoever asked, by whatever edge it leaves. ``detail`` is for who
    runs the app, such as a host or a file: it goes to the log and the terminal alone.
    A subclass is a kind: ``except`` names it, and an edge finds its answer by it, or by
    the nearest class above it. This one alone is for what fits none.
    """

    code: ClassVar[str] = "error"  # for a log or a client, and it survives a rename
    # The level that is usual for this kind, such as logging.ERROR. ``level_of`` has it.
    log_level: ClassVar[int | None] = None
    detail: str | None = None  # here too, for a subclass that skips this __init__
    # What the container was building when this was raised. That is shared, so whatever
    # kind this is, it isn't about what one requester asked for.
    building: str | None = None

    def __init__(self, message: str = "", *, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail

    def __str__(self) -> str:  # a KeyError among the bases would quote it
        return str(self.args[0]) if self.args and self.args[0] else type(self).__name__

    def log_fields(self) -> dict[str, Any]:
        """What a line in the log has of it, which whoever asked never gets. A subclass
        adds its own: ``{**super().log_fields(), "port": self.port}``."""
        fields = {
            "type": type(self).__name__,
            "code": self.code,
            "message": str(self),
            "detail": self.detail,
            "building": self.building,
            "cause": _cause(self),
        }
        return {name: each for name, each in fields.items() if each is not None}

    def __reduce__(self) -> tuple[Any, ...]:  # whatever a subclass's __init__ takes
        return type(self)._copied, (self.args, self.__dict__)

    @classmethod
    def _copied(cls, args: tuple[Any, ...], state: dict[str, Any]) -> Self:
        error = cls.__new__(cls, *args)
        error.args = args
        error.__dict__.update(state)
        return error


class Invalid(KubedError):
    """What was asked can't be done as it is: whoever asked has to change it."""

    code = "invalid"


class NotFound(KubedError):
    """It isn't there."""

    code = "not_found"


class Conflict(KubedError):
    """It isn't in the state that this needs: somebody was first, or it is there."""

    code = "conflict"


class Denied(KubedError):
    """Whoever asks may not."""

    code = "denied"


class Unavailable(KubedError):
    """Something that this needs doesn't answer. It may later."""

    code = "unavailable"


class SetupError(KubedError):
    """The app is configured or put together wrongly: only who runs it can mend it."""

    code = "setup"


# The core's own. Each is still the builtin that it was.
class Missing(SetupError, LookupError):
    """Nothing gives what is needed, or more than one thing does."""

    waits: bool = False  # it is there for whoever waits for it, and who asked doesn't


class Miswired(SetupError, TypeError):
    """What is there doesn't fit together."""


class Misconfigured(SetupError, ValueError):
    """A value of the config is wrong or missing."""


class TooLate(SetupError, RuntimeError):
    """It is in use already, and can't become something else."""


class BrokenExtension(SetupError, ImportError):
    """A module, or what an installed package names in a ``Group``, can't be
    imported."""


def known(error: BaseException) -> list[KubedError]:
    """The foreseen errors that ``error`` is or holds. None when any part of it was not
    foreseen, since the whole of it is a bug then."""
    if isinstance(error, KubedError):
        return [error]
    if not isinstance(error, BaseExceptionGroup):
        return []
    parts = [known(each) for each in error.exceptions]
    return [each for part in parts for each in part] if all(parts) else []


def level_of(error: BaseException, place: int | None = None) -> int:
    """The level to log ``error`` at where the place says ``place``, or nothing. Its
    class can raise that, and never lower it: it wasn't there (RULE-70)."""
    usual = error.log_level if isinstance(error, KubedError) else logging.ERROR
    if place is None:
        return logging.WARNING if usual is None else usual
    return max(place, usual or 0)


def more_of(error: KubedError) -> list[str]:
    """What there is beside its message, for who runs the app."""
    building = f"while building {error.building}" if error.building else None
    cause = f"caused by {cause}" if (cause := _cause(error)) else None
    return [each for each in (error.detail, building, cause) if each]


def _cause(error: KubedError) -> str | None:
    """What it was raised from, and where that was: a bug can be under it."""
    cause = error.__cause__
    if cause is None and not error.__suppress_context__:
        cause = error.__context__
    if cause is None or isinstance(cause, KubedError):
        return _cause(cause) if cause else None
    said = f"{type(cause).__name__}: {cause}".rstrip(": ")
    if at := traceback.extract_tb(cause.__traceback__):
        said += f" ({at[-1].filename}:{at[-1].lineno})"
    return " ".join(said.split())
