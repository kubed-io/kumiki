"""What answers requests until it is stopped (SYS-19)."""

from __future__ import annotations

from abc import ABC, abstractmethod


class Server(ABC):
    """Answers on a port, or on standard input. The app starts it and stops it.

    A module and an app register one with ``@provide``. A label says what it speaks.
    """

    @abstractmethod
    async def serve(self) -> None:
        """Answers until it is told to stop, or has nobody left to answer. It returns
        when what it had begun is finished."""

    @abstractmethod
    async def stop(self) -> None:
        """Takes nothing new, so that ``serve`` ends."""
