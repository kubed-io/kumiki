"""``@worker``: a function that is called round after round, once somebody starts it."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Annotated, Any, TypeVar, overload

from ..interfaces.worker import Worker
from . import records, registry
from .hooks import check_called_once
from .marks import Mark, bound, is_method, mark
from .registry import THE_CONTAINER
from .symbols import Label, label_of, place_of, symbol_of

T = TypeVar("T", bound=Callable[..., Any])


@overload
def worker(function: T, /) -> T: ...
@overload
def worker(
    *, every: float | Callable[..., Any] | None = ..., finish: bool = ...
) -> Callable[[T], T]: ...
def worker(function: Any = None, /, *, every: Any = None, finish: bool = True) -> Any:
    """Makes a ``Worker`` of a function, or of a method of a class that is in the
    container. Its label is the function's name:

        @worker(every=30)
        async def poll(router: Router): ...

        Poll = Annotated[Worker, Label("poll")]

    It does nothing until somebody starts it. Then the function is called round after
    round until somebody stops it, with its needs filled for each.

    ``every`` is the seconds from the start of one round to the next. When a setting
    says it, ``every`` is a function that needs the setting and returns it. Without it
    the function waits by itself for what it works on, and is cancelled when it is
    stopped. With it, the round that has begun is finished first. With
    ``finish=False`` that is cancelled too: it is for a round that can hang, and that
    nobody misses when it is left in the middle.

    One that isn't async runs in a thread, so that everything else goes on meanwhile. It
    has a new one for each round, so what may only be used in the thread that made it,
    such as a connection of SQLite, is for ``async def``. A thread can't be cancelled:
    where that is said above, whoever stops the worker just waits no longer, and the
    round goes on until it returns or the process ends.
    """
    if every is not None and not callable(every) and not every > 0:
        raise ValueError(f"every is a number of seconds above 0, not {every!r}")

    def record(function: T) -> T:
        inner = getattr(function, "__func__", function)
        check_called_once(inner, "@worker")
        if is_method(function):

            def made(cls: type, name: str, symbol: Any) -> registry.Classifier:
                of = cls, name, symbol
                return _Made(getattr(cls, name), name, every, finish, of)

            mark(function, Mark(Worker, inner.__name__, made))
            return function
        if "." in getattr(function, "__qualname__", "."):
            raise TypeError(
                f"{place_of(function)} is defined inside a function, and @worker is "
                "for what a file or a class defines"
            )
        registry.CLASSIFIERS.append(_Made(function, function.__name__, every, finish))
        return function

    return record if function is None else record(function)


class _Made(registry.Classifier):
    """A loop, which is made when somebody asks for it."""

    stands_for = False

    def __init__(
        self,
        function: Any,
        label: str,
        every: Any,
        finish: bool,
        of: tuple[type, str, Any] | None = None,
    ) -> None:
        """``of`` is the class of a method, its name there, and what the object is got
        by."""
        super().__init__(function, Annotated[Worker, Label(label)])
        self.of = of

        def give(container: Any) -> Worker:
            from ..serving.loop import Loop

            now = container.meanings.changes.trace(self).symbol
            calls = bound(*of) if of else function
            return Loop(container, calls, label_of(now) or label, every, finish)

        needs = inspect.Parameter(
            "container", inspect.Parameter.KEYWORD_ONLY, annotation=THE_CONTAINER
        )
        give.__signature__ = inspect.Signature([needs])  # type: ignore[attr-defined]
        give.__wrapped__ = function  # type: ignore[attr-defined]
        give.__module__, give.__qualname__ = function.__module__, function.__qualname__
        if of:
            give.__module__, give.__qualname__ = (
                of[0].__module__,
                f"{of[0].__qualname__}.{of[1]}",
            )
        self.give = give

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self.give

    @property
    def place(self) -> str:
        return records.place_in(*self.of) if self.of else place_of(self.made)
