"""``def`` or ``async def``: an author writes whichever fits, and what has to be awaited
is.

What runs in order, such as a command, a hook or a factory, stays on the event loop.
What runs beside other things, as a worker does, and isn't async has a thread. What is
called where nobody can wait is refused when it is async, where it is declared.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from contextvars import copy_context
from typing import Any

log = logging.getLogger("kubed.core")


def is_async(function: Any) -> bool:
    """Whether it has to be awaited, by how it is written: a function, a method, or an
    object with ``__call__``. One that hands on what another gives can't be told."""
    inner = inspect.unwrap(getattr(function, "__func__", function))
    its_call = getattr(type(inner), "__call__", None)  # noqa: B004 - for what it is
    return any(map(inspect.iscoroutinefunction, (inner, its_call)))


def never_awaited(function: Any, name: str) -> None:
    """An error for an async ``function`` where nobody waits for what it gives."""
    if is_async(function):
        raise TypeError(
            f"{name} is async, and it is called without waiting: write it with def"
        )


def never_awaited_in(cls: type, *names: str) -> None:
    """The same for those methods of ``cls``."""
    for name in names:
        never_awaited(getattr(cls, name), f"{name} of {cls.__qualname__}")


async def beside(function: Callable[..., Any], says: str, /, **given: Any) -> Any:
    """What ``function`` gives, while everything else goes on. One that isn't async runs
    in a thread, with the context of whoever calls this.

    Nothing can cut a thread off. When this is cancelled it goes on without anybody, and
    the log says so of what it ``says``. It is no thread of ``asyncio.to_thread``, since
    Python waits for all of those before a process ends, also for one that hangs.
    """
    if is_async(function):
        return await function(**given)
    done: Future[tuple[Any, BaseException | None]] = Future()
    done.set_running_or_notify_cancel()  # or who cancels this would cancel that
    context = copy_context()

    def runs() -> None:
        ended: tuple[Any, BaseException | None]
        try:
            ended = context.run(function, **given), None
        except BaseException as error:  # noqa: BLE001 - it is raised below
            ended = None, error
        done.set_result(ended)

    threading.Thread(target=runs, name=says, daemon=True).start()
    try:
        found, error = await asyncio.wrap_future(done)
    except asyncio.CancelledError:
        if not done.done():
            log.warning("%s goes on in its thread, which nothing can cut off", says)
            done.add_done_callback(lambda done: _after_all(says, done.result()[1]))
        raise
    if error is not None:
        raise error
    return await found if inspect.isawaitable(found) else found


def _after_all(says: str, error: BaseException | None) -> None:
    if error is not None:
        log.warning("%s failed, after nobody waited for it", says, exc_info=error)
