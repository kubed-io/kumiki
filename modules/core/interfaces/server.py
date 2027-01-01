"""What answers requests until it is stopped (SYS-19)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..registry.running import command


class Server(ABC):
    """Answers on a port, or on standard input.

    A module and an app register one with ``@provide(symbol=Server)``, and the app has
    the command ``serve`` then. A label says what it speaks.

    Whoever calls ``serve``, the command or an app's own, has the same around it: the
    log says that the app has started and why it stops, and when the app is told to,
    ``stop`` is called, what was begun is finished, and ``serve`` returns. So a class
    writes the two, and nothing of that (``serving/serve.py``).
    """

    @command
    @abstractmethod
    async def serve(self) -> None:
        """Answers until it is told to stop.

        Or until it has nobody left to answer. It returns when what it had begun is
        finished."""

    @abstractmethod
    async def stop(self) -> None:
        """Takes nothing new, so that ``serve`` ends."""

    def __init_subclass__(cls, **given: Any) -> None:
        super().__init_subclass__(**given)
        from ..serving.serve import around

        serve = cls.serve
        if serve is not Server.serve and not hasattr(serve, "__kubed_around__"):
            cls.serve = around(serve)  # type: ignore[method-assign]
