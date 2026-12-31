"""One time limit for all of stopping, whatever hangs (RULE-46).

Each step may take half of the time that is left, so there is always some for the next.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextvars import ContextVar
from time import monotonic
from typing import Any


class Limit:
    def __init__(self, seconds: float) -> None:
        self.ends = monotonic() + seconds

    def left(self) -> float:
        return max(0.0, self.ends - monotonic())

    async def run(self, awaitable: Awaitable[Any], what: str) -> Any:
        """What ``awaitable`` gives. It is cancelled when it takes too long, and left
        behind when it goes on all the same."""
        task = asyncio.ensure_future(awaitable)
        try:
            await asyncio.wait([task], timeout=self.left() / 2)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if task.done():
            return task.result()
        task.cancel()
        await asyncio.wait([task], timeout=self.left() / 4)
        if task.done() and not task.cancelled():
            task.exception()  # asyncio logs one that nobody reads
        raise TimeoutError(f"{what} took too long to stop")


# Set while an app stops: closing by hand has no limit.
LIMIT: ContextVar[Limit | None] = ContextVar("kubed_core_limit", default=None)


async def limited(awaitable: Awaitable[Any], what: str) -> Any:
    limit = LIMIT.get()
    return await (awaitable if limit is None else limit.run(awaitable, what))
