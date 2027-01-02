"""``@hook``: what somebody may look for by a name, and call."""

from __future__ import annotations

import inspect
import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from . import registry
from .marks import own_names
from .records import _OfMethod, record
from .symbols import name_of, place_of

T = TypeVar("T")

_NUMBERS = itertools.count()


@dataclass(eq=False)
class Hook:
    """What ``@hook`` makes of a function. Its label in the container is where it is
    looked for, and its own name after that: ``command:start:before:check_rabbit``. For
    one container alone it goes in as anything does:

        container.provide(Annotated[Hook, Label("order:placed:mail")], Hook(mail))
    """

    function: Callable[..., Any]
    # Within a file, the order that it is written in.
    number: int = field(default_factory=lambda: next(_NUMBERS), repr=False)


def hook(*at: str, name: str | None = None) -> Callable[[T], T]:
    """Has a function called by whoever looks for the name ``at``, which is given whole
    or in its parts. A method is one when its class is in the container, and a class
    when it has ``__call__``:

        @hook("command:start:before")            # before the command start
        async def check_rabbit(rabbit: Rabbit): ...

        @hook("command", "*", "after")           # after every command
        def twice(result): return result * 2

    No name means anything by itself: this is called because what runs commands looks
    for it. ``Hooks`` is for an app that has something of its own to tell.

    Its needs are filled. What is passed goes to the parameter that it fits by its type,
    or else to the one that the container doesn't fill, if there is one. What it returns
    takes the place of that, and ``None`` leaves it as it is.
    """
    if not at or not all(isinstance(each, str) and each for each in at):
        raise TypeError(
            "@hook takes the name that it is looked for by, as in "
            '@hook("command:start:before")'
        )
    if name is not None and (not name or ":" in name):  # or nobody would find it
        raise TypeError(f"a hook has a name without a colon, and not {name!r}")

    def put(made: T) -> T:
        its: Any = getattr(made, "__func__", made)
        if of := inspect.isclass(its):
            if "__call__" not in own_names(its):
                raise TypeError(f"{place_of(its)} has no __call__, so it is no hook")
            its = its.__call__
        check_called_once(its, "@hook")
        label = ":".join((*at, name or getattr(made, "__name__", its.__name__)))
        if of:
            call = _OfMethod(Hook(its), label, its, made, "__call__", made)  # type: ignore[arg-type]
            registry.CLASSIFIERS.append(call)
        else:
            record(Hook(made), label, made)  # type: ignore[arg-type]
        return made

    return put


def check_called_once(function: Any, where: str) -> None:
    """An error for what would be called and do nothing, or would stay for every app
    each time that a function runs."""
    if inspect.isclass(function) or not callable(function):
        raise TypeError(f"{where} takes a function, not {name_of(function)}")
    if name_of(function).rpartition(".")[0].endswith("<locals>"):
        raise TypeError(
            f"{place_of(function)} is defined inside a function, and {where} is for "
            "what a file or a class defines"
        )
    inner = inspect.unwrap(function)
    if inspect.isgeneratorfunction(inner) or inspect.isasyncgenfunction(inner):
        raise TypeError(
            f"{name_of(function)} yields, and {where} is for what is called and ends: "
            "what opens something for a call and closes it is for "
            '@provide(lifetime="transient")'
        )
