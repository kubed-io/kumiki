"""``@command`` and ``@worker``: what an app runs, beside its server.

Only the app's own count (SYS-9, SYS-20): a plugin's commands are named in the app's
extension group, and nothing that a plugin brings starts by itself.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar, overload

from ..interfaces import Server
from . import registry
from .hooks import check_called_once
from .symbols import TRANSIENT, Label, name_of, place_of, symbol_of

T = TypeVar("T", bound=Callable[..., Any])


@dataclass(frozen=True)
class Command:
    """A function that is run by its name, which is its label in the container."""

    function: Any
    name: str


@dataclass(frozen=True)
class Worker:
    """A function that is called round after round."""

    function: Any
    name: str
    every: Any = None


def classified(name: str, loaded: Any) -> registry.Classifier:
    """What a plugin's entry point gives, under its name: a function is a command, and a
    class is a server."""
    if inspect.isclass(loaded):
        return registry.Classifier(loaded, Annotated[Server, Label(name)])
    check_called_once(loaded, name)
    return _thing(loaded, name, Command(loaded, name))


def _thing(function: Any, label: str, thing: Any) -> registry.Classifier:
    """``thing`` as it is, under its type and ``label``."""

    def give() -> Any:
        return thing

    # What the container asks a factory: where it is from, and whether it is another.
    give.__module__, give.__qualname__ = function.__module__, function.__qualname__
    symbol = Annotated[type(thing), Label(label)]
    return _Thing(function, symbol, give)


class _Thing(registry.Classifier):
    def __init__(self, function: Any, symbol: Any, give: Any) -> None:
        super().__init__(function, symbol, TRANSIENT)
        self.give = give

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self.give


@overload
def command(function: T, /) -> T: ...
@overload
def command(name: str, /) -> Callable[[T], T]: ...
def command(given: Any, /) -> Any:
    """Has a function run by ``app.run(name)``, with its needs filled.

    Without a name it has the function's, with hyphens. What it returns is printed, and
    an ``Exit`` is the exit code.
    """

    def record(function: T, name: str) -> T:
        _check(function, "@command")
        registry.CLASSIFIERS.append(_thing(function, name, Command(function, name)))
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
        thing = Worker(function, name_of(function), every)
        label = f"{function.__module__}.{thing.name}"
        registry.CLASSIFIERS.append(_thing(function, label, thing))
        return function

    return record if function is None else record(function)


def _check(function: Any, decorator: str) -> None:
    check_called_once(function, decorator)
    if "." in getattr(function, "__qualname__", "."):
        raise TypeError(
            f"{place_of(function)} isn't a function of a module, and {decorator} is "
            "for one: what it works on is a parameter of it"
        )
