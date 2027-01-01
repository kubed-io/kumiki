"""One time limit for what goes on after an app was told to stop (RULE-46).

Each step may take half of the time that is left, so there is always some for the next.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextvars import ContextVar
from time import monotonic
from typing import Any


class Limit:
    def __init__(self, seconds: float, since: float | None = None) -> None:
        self.ends = (monotonic() if since is None else since) + seconds

    def left(self) -> float:
        return max(0.0, self.ends - monotonic())

    async def run(self, awaitable: Awaitable[Any], what: str) -> Any:
        """What ``awaitable`` gives. It is cancelled when it takes too long, and left
        behind when it goes on all the same."""
        task = asyncio.ensure_future(held(awaitable))
        try:
            await asyncio.wait([task], timeout=self.left() / 2)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if task.done():
            value, leaving = task.result()
            if leaving is not None:
                raise leaving
            return value
        task.cancel()
        await asyncio.wait([task], timeout=self.left() / 4)
        if task.done() and not task.cancelled():
            task.exception()  # asyncio logs one that nobody reads
        raise TimeoutError(f"{what} took too long to stop")


async def held(awaitable: Awaitable[Any]) -> tuple[Any, BaseException | None]:
    """What ``awaitable`` gives, and how it left: when a ``SystemExit`` gets out of a
    task, asyncio ends the loop there and then."""
    try:
        return await awaitable, None
    except (SystemExit, KeyboardInterrupt) as leaving:
        return None, leaving


# Set once an app was told to stop. What goes on without that has no limit.
LIMIT: ContextVar[Limit | None] = ContextVar("kubed_core_limit", default=None)


async def limited(awaitable: Awaitable[Any], what: str) -> Any:
    limit = LIMIT.get()
    return await (awaitable if limit is None else limit.run(awaitable, what))
