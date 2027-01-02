"""What answers requests until it is stopped (SYS-19)."""

from __future__ import annotations

import asyncio
import inspect
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar, TypeVar, overload

from kubed.core import Label, name_of, provide

T = TypeVar("T")


class Server(ABC):
    """Answers from ``start`` until ``stop``, on a port or on standard input. Nothing
    calls the two by itself: the commands of ``ServerModule`` do, with what goes around
    them, and so can a command of an app's own."""

    @abstractmethod
    async def start(self) -> None:
        """Returns once it answers. Nothing is left of one that fails at that, or that
        is cancelled before."""

    @abstractmethod
    async def stop(self) -> None:
        """Takes nothing new, and returns once what had begun is finished. A request
        can't wait for that, since it has begun too: it tells the app, ``run.stop()``.
        """

    async def ended(self) -> None:
        """Returns when it has ended by itself, and raises why, if that was an error.
        It is for a class that can tell, such as one that keeps the task that it goes
        on in. Without it nobody hears of such an end."""
        await asyncio.Event().wait()


@dataclass(frozen=True)
class Draining:
    """A server was told to stop, and it still answers. Once the hooks on this have run
    it takes nothing new. So it is for what has requests wait, which they can't finish
    by themselves, and for the time that it takes until nobody sends any more."""

    last_first: ClassVar[bool] = True


@overload
def server(made: T, /) -> T: ...
@overload
def server(label: str | None = None, /) -> Callable[[T], T]: ...
def server(made: Any = None, /) -> Any:
    """Puts a class that extends ``Server``, or a function that gives one, in the
    container as the app's. Of several, each has a label: ``@server("admin")``."""
    label = made if isinstance(made, str) else None

    def record(made: Any) -> Any:
        if inspect.isclass(made) and not issubclass(made, Server):
            raise TypeError(f"{name_of(made)} has @server, and doesn't extend Server")
        symbol: Any = Server if label is None else Annotated[Server, Label(label)]
        return provide(symbol=symbol)(made)

    return record if made is None or label is not None else record(made)
