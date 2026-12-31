"""What answers requests until it is stopped (SYS-19)."""

from __future__ import annotations

from abc import ABC, abstractmethod


class Server(ABC):
    """Answers on a port, or on standard input. The app starts it and stops it.

    A library names its own in ``servers.kubed.io``, by what it speaks, and an app
    registers one of its own with ``@provide``.
    """

    @abstractmethod
    async def serve(self) -> None:
        """Answers until it is told to stop, or has nobody left to answer. It returns
        when what it had begun is finished."""

    @abstractmethod
    async def stop(self) -> None:
        """Takes nothing new, so that ``serve`` ends."""
