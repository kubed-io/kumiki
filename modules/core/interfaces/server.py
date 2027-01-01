"""What answers requests until it is stopped (SYS-19)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from ..registry.running import command

if TYPE_CHECKING:
    from ..serving.serve import Serving


class Server(ABC):
    """Answers on a port, or on standard input.

    A module and an app register one with ``@provide(symbol=Server)``, and the app has
    the commands ``start``, ``stop`` and ``serve`` then. A label says what it speaks.

    A class writes ``serve``, which answers until ``stop`` is called, and ``stop``,
    which tells it that and may return at once. What goes on around the two is the same
    for every server and whoever calls them: the log says that it serves and why it
    stops, what was begun is finished, and an error comes out (``serving/serve.py``).
    """

    _serving: Serving | None = None  # from its start until it has stopped
    _spent = False  # it has served, and another is made for the next time

    @command
    async def start(self) -> None:
        """Answers from then on, and returns.

        What was started goes on after the command that did it, until ``stop``. One
        that is started is left as it is."""
        from ..serving.serve import start

        await start(self)

    @command
    @abstractmethod
    async def serve(self) -> None:
        """Answers until it is told to stop.

        Or until it has nobody left to answer. It returns when what it had begun is
        finished."""

    @command
    @abstractmethod
    async def stop(self) -> None:
        """Takes nothing new, and returns when what had begun is finished.

        One that isn't started is left as it is."""

    async def answering(self) -> None:  # noqa: B027 - most answer at once
        """Returns once it answers. A class whose ``serve`` first has something to do,
        such as taking a port, says here when that is done, and ``start`` waits."""

    def __init_subclass__(cls, **given: Any) -> None:
        super().__init_subclass__(**given)
        from ..serving.serve import around_serve, around_stop

        for name, around in (("serve", around_serve), ("stop", around_stop)):
            its, theirs = getattr(cls, name), getattr(Server, name)
            if its is not theirs and not hasattr(its, "__kubed_around__"):
                setattr(cls, name, around(its))
