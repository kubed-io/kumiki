"""How what runs in a task leaves it, when that isn't by an ``Exception``."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any


async def held(awaitable: Awaitable[Any]) -> tuple[Any, BaseException | None]:
    """What ``awaitable`` gives, and how it left: when a ``SystemExit`` gets out of a
    task, asyncio ends the loop there and then."""
    try:
        return await awaitable, None
    except (SystemExit, KeyboardInterrupt) as leaving:
        return None, leaving


def uncancelled() -> None:
    """For a task that has heard that it is cancelled, and goes on to end in its own
    way: a ``TaskGroup`` that it opens from here on would end at once."""
    task = asyncio.current_task()
    while task is not None and task.uncancel():
        pass
