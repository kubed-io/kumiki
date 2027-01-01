"""One run of an app: what tells it to stop, such as a signal."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any

from .leaving import uncancelled

SIGNALS = (signal.SIGTERM, signal.SIGINT)

# The app that something runs in, for what has no container to ask: a server that is
# called, and a worker that is started.
APP: ContextVar[Any] = ContextVar("kubed_core_app", default=None)


class Run:
    """The command of an app that runs now, and whether it was told to stop. Whoever
    needs this can tell it, from any thread: ``run.stop()``. How long it takes then is
    for what stops to know.

    There is one for an app, whatever it runs. So something that is kept for longer than
    one command, such as a service, has the one that is about the command that runs.

    The first signal tells it, and the next one ends the process, whatever the app does
    by then: another command, or none.
    """

    def __init__(
        self, name: str, version: Callable[[], str | None] = lambda: None
    ) -> None:
        self.name = name
        self.version = version
        self.going = False
        self.signalled = False  # in this command or an earlier one
        self._begin()

    def _begin(self) -> None:
        self.told = False
        self.cancelled = False  # and what runs was, so that it knows
        self.holds = False  # it is there to go on until it is told to stop
        self.error: BaseException | None = None  # what it stops for
        self.signal: int | None = None
        self.reason = "it was told to"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event = asyncio.Event()
        self._breaks = False
        self._wakes: tuple[socket.socket, socket.socket] | None = None

    @contextmanager
    def one(self) -> Iterator[None]:
        """One command, from nothing."""
        self._begin()
        self.going = True
        try:
            with self._guarded():
                yield
        finally:
            self.going = False
            self.told = True  # for what was left behind

    async def told_to_stop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._let_signals_wake(self._loop)
        if not self.told:
            await self._event.wait()

    def _let_signals_wake(self, loop: asyncio.AbstractEventLoop) -> None:
        """A signal that comes just before the loop waits, or to another thread, doesn't
        end that wait, and Python would handle it only after it. So each one writes to a
        socket that the loop reads."""
        if self._wakes is None:
            return
        reads, writes = self._wakes
        with suppress(NotImplementedError):  # a loop of Windows, which does it itself
            loop.add_reader(reads, _emptied, reads)
            signal.set_wakeup_fd(writes.fileno(), warn_on_full_buffer=False)

    def stop(self, error: BaseException | None = None, reason: str = "") -> None:
        """Tells it to stop, from any thread. ``error`` is why, and comes out at the end
        before any other. ``reason`` is for the log."""
        if reason and not self.told:
            self.reason = reason
        self.told = True
        self.error = self.error or error
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._event.set)

    def heard(self) -> bool:
        """For what was cancelled: whether that is how it is told to stop. If so, it has
        heard it, and goes on to end in its own way."""
        if self.cancelled:
            uncancelled()
        return self.cancelled

    async def catch_up(self) -> None:
        """When it was told to stop while the loop was held up, what runs is cancelled
        here, and not where it waits next."""
        while self.going and self.told and not self.cancelled:
            await asyncio.sleep(0)

    async def over(self) -> None:
        """For a command that has ended: what it was told until now was for it, and not
        for the hooks after it."""
        try:
            await self.catch_up()
        except asyncio.CancelledError:
            if not self.heard():
                raise

    @contextmanager
    def breakable(self) -> Iterator[None]:
        """While something runs that isn't async, and so holds up the loop: a signal
        raises in it, as Python's own does, and it ends as if it was cancelled."""
        self._breaks = True
        try:
            yield
        except KeyboardInterrupt:
            if self.signal is None:
                raise
            self.cancelled = True
            raise asyncio.CancelledError from None
        finally:
            self._breaks = False

    @contextmanager
    def _guarded(self) -> Iterator[None]:
        """Handles the signals until the command has ended (RULE-47). In any thread but
        the main one the process is somebody else's, and they are too."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        before = {each: signal.signal(each, self._signalled) for each in SIGNALS}
        woke = signal.set_wakeup_fd(-1)  # as it was
        signal.set_wakeup_fd(woke)
        self._wakes = socket.socketpair()
        for each in self._wakes:
            each.setblocking(False)
        try:
            yield
        finally:
            signal.set_wakeup_fd(woke)
            if self._loop is not None and not self._loop.is_closed():  # it goes on
                with suppress(NotImplementedError):
                    self._loop.remove_reader(self._wakes[0])
            for each in self._wakes:
                each.close()
            # Once one came they stay ours, as the next has to end the process wherever
            # it is by then. Python would first run the ``finally`` of a main function,
            # and the system keeps a SIGTERM from the first process of a container.
            if not self.signalled:
                for each, handler in before.items():
                    signal.signal(each, handler)

    def _signalled(self, number: int, _frame: Any) -> None:
        if self.signalled:
            os._exit(128 + number)
        self.signalled, self.signal = True, number
        self.reason = f"on {signal.Signals(number).name}"
        self.stop()
        if self._breaks:
            raise KeyboardInterrupt


def _emptied(reads: socket.socket) -> None:
    with suppress(OSError):  # nothing is left in it
        reads.recv(4096)
