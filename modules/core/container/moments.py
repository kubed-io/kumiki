"""What is told before and after something runs, and the errors on the way."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from typing import Any

from ..leaving import uncancelled
from ..run import Run
from .container import Container

log = logging.getLogger("kubed.core")


async def between(
    container: Container,
    doing: Callable[[], Awaitable[Any]],
    starting: Any,
    ended: Callable[..., Any],
) -> Any:
    """What ``doing`` gives, between the two moments. Its error is the one that is
    raised, whatever a hook adds to it. What was cancelled has ended too, and that is
    its error. The hooks after it run as if it hadn't been, and when the app is told to
    stop while they run, that cuts none of them off."""
    run = container.values.get(Run)
    try:
        with run.ends(False) if run else nullcontext():
            await container.tell(starting)
            result = await doing()
    except (Exception, SystemExit, asyncio.CancelledError) as error:
        uncancelled()
        left_well = isinstance(error, SystemExit) and not error.code
        try:
            with run.ends(True) if run else nullcontext():
                await container.tell(ended() if left_well else ended(error))
        except asyncio.CancelledError:
            pass  # a hook was cut off, and each was called
        except BaseException as other:  # noqa: BLE001 - the first is raised
            also(other)
        raise
    with run.ends(True) if run else nullcontext():
        await container.tell(ended())
    return result


def also(error: BaseException) -> None:
    """For an error that came after the one that is raised."""
    log.error("another error, after the first", exc_info=error)
