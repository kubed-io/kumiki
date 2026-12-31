"""What is told before and after something runs, and the errors on the way."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .container import Container

log = logging.getLogger("kubed.core")


async def between(
    container: Container,
    doing: Callable[[], Awaitable[Any]],
    starting: Any,
    ended: Callable[..., Any],
) -> Any:
    """What ``doing`` gives, between the two moments. Its error is the one that is
    raised, whatever a hook adds to it."""
    try:
        await container.tell(starting)
        result = await doing()
    except (Exception, SystemExit) as error:
        left_well = isinstance(error, SystemExit) and not error.code
        others: list[BaseException] = []
        await collected(container.tell(ended() if left_well else ended(error)), others)
        for other in others:
            also(other)
        raise
    await container.tell(ended())
    return result


def also(error: BaseException) -> None:
    """For an error that came after the one that is raised."""
    log.error("another error, after the first", exc_info=error)


async def collected(step: Awaitable[Any], errors: list[BaseException]) -> None:
    try:
        await step
    except BaseException as error:  # noqa: BLE001 - the rest has to stop too
        errors.append(error)
