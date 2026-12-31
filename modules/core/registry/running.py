"""``@command`` and ``@worker``: what an app runs, beside its server.

Only the app's own count (SYS-9, SYS-20): a plugin's commands are named in the app's
extension group, and nothing that a plugin brings starts by itself.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar, overload

from .hooks import check_called_once
from .registry import Recorded
from .symbols import name_of, place_of

T = TypeVar("T", bound=Callable[..., Any])


class Command(Recorded):
    """A function that runs once, by its name."""

    def __init__(self, function: Any, name: str) -> None:
        super().__init__(function)
        self.name = name


class Worker(Recorded):
    """A function that is called round after round."""

    def __init__(self, function: Any, every: Any) -> None:
        super().__init__(function)
        self.name = name_of(function)
        self.every = every


# Append-only, as CLASSIFIERS is.
COMMANDS: list[Command] = []
WORKERS: list[Worker] = []


@overload
def command(function: T, /) -> T: ...
@overload
def command(name: str, /) -> Callable[[T], T]: ...
def command(given: Any, /) -> Any:
    """Has a function run by ``app.exec(name)``, with its needs filled.

    Without a name it has the function's, with hyphens. An ``int`` that it returns is
    the exit code, and anything else is printed.
    """

    def record(function: T, name: str) -> T:
        _check(function, "@command")
        COMMANDS.append(Command(function, name))
        return function

    if isinstance(given, str):
        return lambda function: record(function, given)
    return record(given, name_of(given).replace("_", "-"))


@overload
def worker(function: T, /) -> T: ...
@overload
def worker(*, every: float | Callable[..., Any] | None = ...) -> Callable[[T], T]: ...
def worker(function: Any = None, /, *, every: Any = None) -> Any:
    """Has a function called round after round for as long as the app serves, with its
    needs filled for each.

    ``every`` is the seconds from the start of one round to the next. When a setting
    says it, ``every`` is a function that needs the setting and returns it. Without it
    the function waits by itself for what it works on, and is cancelled when the app
    stops. With it, the round that has begun is finished first.
    """
    if every is not None and not callable(every) and not every > 0:
        raise ValueError(f"every is a number of seconds above 0, not {every!r}")

    def record(function: T) -> T:
        _check(function, "@worker")
        WORKERS.append(Worker(function, every))
        return function

    return record if function is None else record(function)


def _check(function: Any, decorator: str) -> None:
    check_called_once(function, decorator)
    if "." in getattr(function, "__qualname__", "."):
        raise TypeError(
            f"{place_of(function)} isn't a function of a module, and {decorator} is "
            "for one: what it works on is a parameter of it"
        )
