"""``@hook``: what is called when a moment is told.

A moment is a class, defined by whoever tells it. A function is recorded here, for every
container. A method is only marked, since it is called on an object, and the container
finds it on those that it has built (RULE-42).
"""

from __future__ import annotations

import inspect
import itertools
from collections.abc import Callable
from typing import Any, TypeVar

from .registry import Recorded
from .symbols import name_of

T = TypeVar("T")
Names = frozenset[str] | None

MARK = "__kubed_hooks__"  # on a method: its moments, each with its number and commands

_NUMBERS = itertools.count()  # within a file, the order that it is written in


class Hook(Recorded):
    """A function that is called at ``moment``, as it was written or put on a run.

    As the kind of a thing it has the function's name for its label, or a method's with
    its class: ``remove(Hook, "connect")``, ``remove(Hook, "RabbitModule.connect")``."""

    def __init__(
        self,
        moment: type,
        function: Any,
        names: Names = None,
        when: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(function)
        self.moment = moment
        self.names = names
        self.when = when
        self.number = next(_NUMBERS)


# Append-only, as CLASSIFIERS is.
HOOKS: list[Hook] = []


def hook(moment: type) -> Callable[[T], T]:
    """Has a function, or a method, called whenever ``moment`` is told.

    Its parameter of the type ``moment`` gets the moment itself, and its other needs are
    filled as a factory's are. So a function has its needs built. A method is called
    only on an object that is built already, and for a class that overrides it, what
    overrides it is called.
    """
    check_moment(moment, "@hook")
    return hooked(moment, None, "@hook")


def hooked(moment: type, names: Names, said: str) -> Callable[[T], T]:
    """``@hook(moment)``, for the commands ``names`` alone when there are any."""

    def record(made: T) -> T:
        inner = made.__func__ if isinstance(made, (classmethod, staticmethod)) else made
        check_called_once(inner, said)
        outer = getattr(inner, "__qualname__", "").rpartition(".")[0]
        if not hasattr(inner, "__qualname__") or outer.endswith("<locals>"):
            raise TypeError(
                f"{name_of(inner)} is defined inside a function, and {said} is for "
                "what a file or a class defines: use container.hook(...) for it"
            )
        if outer:
            marks = (*vars(inner).get(MARK, ()), (moment, next(_NUMBERS), names))
            setattr(inner, MARK, marks)
        else:
            HOOKS.append(Hook(moment, inner, names))
        return made

    return record


def called(function: Any) -> str:
    """What a hook goes by, with the package or file that it is from."""
    inner = getattr(function, "__func__", function)
    return f"{inner.__module__}.{inner.__qualname__}"


def check_moment(moment: Any, where: str) -> None:
    if not inspect.isclass(moment):
        raise TypeError(
            f"{where} needs a moment, which is a class, and not {name_of(moment)}"
        )


def check_called_once(function: Any, where: str) -> None:
    """An error for what would be called and do nothing."""
    if inspect.isclass(function) or not callable(function):
        raise TypeError(f"{where} takes a function, not {name_of(function)}")
    inner = inspect.unwrap(function)
    if inspect.isgeneratorfunction(inner) or inspect.isasyncgenfunction(inner):
        raise TypeError(
            f"{name_of(function)} yields, and {where} is for what is called and ends: "
            "what opens something for a call and closes it is for "
            '@provide(lifetime="transient")'
        )
