"""The stop of a uvicorn server, known as soon as its signal lands.

``stop_hook()`` wraps ``uvicorn.Server.handle_exit``, the method uvicorn's SIGINT and
SIGTERM handlers call, so the stop is known the moment the signal lands, before uvicorn
starts its wait. It patches uvicorn's class for the life of the hook, checked against
uvicorn 0.54.0, whose ``capture_signals()`` binds ``self.handle_exit`` inside
``serve()``.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

import uvicorn

__all__ = ["Stop", "stop_hook"]


class Stop:
    """Whether the server has begun to stop, and an event that is set when it has.

    The event belongs to the running loop that asks for it: a loop other than the last
    one's gets a new event, which starts set when the stop came first. The stop is
    recorded from a signal handler, so the event is set through
    ``call_soon_threadsafe``, and not at all once its loop is closed. ``reset()`` gives
    a new run a stop that has not come.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.stopping = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event: asyncio.Event | None = None

    def event(self) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        if self._event is None or self._loop is not loop:
            self._loop = loop
            self._event = asyncio.Event()
            if self.stopping:
                self._event.set()
        return self._event

    def record(self) -> None:
        self.stopping = True
        event, loop = self._event, self._loop
        if event is not None and loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(event.set)


@contextmanager
def stop_hook(stop: Stop | None = None) -> Iterator[Stop]:
    """``uvicorn.Server.handle_exit`` records the stop first, while the hook is open.

    Yields the ``Stop`` it records to: ``stop``, the server's own, shared with the
    reads that wait (RES-21), or a new one when None. The original method is put back
    on exit, however the block ends. sse-starlette replaces the method with its own when
    it is imported, which ``QuickMCP()`` does, so by ``run()`` the original is
    sse-starlette's, and it calls uvicorn's.
    """
    if stop is None:
        stop = Stop()
    original = uvicorn.Server.handle_exit

    @functools.wraps(original)
    def handle_exit(self: uvicorn.Server, sig: int, frame: FrameType | None) -> None:
        stop.record()
        original(self, sig, frame)

    uvicorn.Server.handle_exit = handle_exit  # type: ignore[method-assign]
    try:
        yield stop
    finally:
        uvicorn.Server.handle_exit = original  # type: ignore[method-assign]
