"""For a server that goes on in a task of its own, as most libraries' do."""

from __future__ import annotations

import asyncio
from typing import Any


async def answers(task: asyncio.Task[Any], up: asyncio.Event) -> None:
    """Returns once ``up`` is set, or raises what ``task`` ends with before that.
    Whoever gives up waiting ends the task."""
    waiting = asyncio.create_task(up.wait())
    try:
        await asyncio.wait([task, waiting], return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        task.cancel()
        await asyncio.wait([task])
        raise
    finally:
        waiting.cancel()
    if task.done():
        task.result()


async def ended(task: asyncio.Task[Any]) -> None:
    """Returns when ``task`` has, and raises its error. It goes on when whoever waits
    here doesn't."""
    await asyncio.wait([task])
    task.result()
