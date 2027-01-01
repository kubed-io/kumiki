"""One run of an app: the signals, and the time that it has to stop in."""

from __future__ import annotations

import asyncio
import atexit
import os
import queue
import signal
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from time import monotonic
from typing import Any

SIGNALS = (signal.SIGTERM, signal.SIGINT)


class Run:
    """One use of an app: whether it was told to stop, and the end that it must have.
    What runs can ask for it.

    A signal can come before there is a loop, and while the loop is held up. So what
    ends the process is a thread, which is told through a queue, as that is safe in a
    signal's handler.
    """

    def __init__(
        self,
        name: str,
        within: float,
        version: Callable[[], str | None] = lambda: None,
        line: Callable[[str], str] = str,
    ) -> None:
        self.name = name
        self.within = within
        self.version = version
        self.line = line  # how the log writes what the thread has to say
        self.started: float | None = None  # when it had all that it serves
        self.told = False
        self.cancelled = False  # and what runs was, so that it knows
        self.serves = False  # its reader is a log, and not whoever typed a command
        self.error: BaseException | None = None  # what it stops for
        self.signal: int | None = None
        self.reason = "it was told to"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event = asyncio.Event()
        self._news: queue.SimpleQueue[float | None] = queue.SimpleQueue()
        self._since: float | None = None
        self._breaks = False
        self._guard: threading.Thread | None = None  # whose handlers the signals have
        self._wakes: tuple[socket.socket, socket.socket] | None = None

    async def told_to_stop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._let_signals_wake(self._loop)
        if not self.told:
            await self._event.wait()

    def _let_signals_wake(self, loop: asyncio.AbstractEventLoop) -> None:
        """A signal that comes just before the loop waits, or to another thread, doesn't
        end that wait, and Python would handle it only after it. So each one writes to a
        socket that the loop reads."""
        if self._wakes is None or threading.current_thread() is not self._guard:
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
        self.stopping()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._event.set)

    def heard(self) -> bool:
        """For what was cancelled: whether that is how it is told to stop. If so, it has
        heard it, and goes on to end in its own way."""
        if self.cancelled and (task := asyncio.current_task()) is not None:
            task.uncancel()  # or a TaskGroup that it opens later would end at once
        return self.cancelled

    def stopping(self) -> float:
        """Starts the time that is left, once, and says when that was."""
        if self._since is None:
            self._since = monotonic()
            self._news.put(self._since)
        return self._since

    def left(self) -> float:
        """The seconds that are left to stop in, for a server to share them out. They
        run from when it was told to, or from now."""
        return max(0.0, self.stopping() + self.within - monotonic())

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
            raise asyncio.CancelledError from None
        finally:
            self._breaks = False

    @contextmanager
    def guarded(self) -> Iterator[None]:
        """Handles the signals until everything is closed (RULE-47), and ends the
        process when that takes too long. In any thread but the main one the process is
        somebody else's, and it does neither."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        threading.Thread(target=self._watch, daemon=True, name="stop-limit").start()
        before = {each: signal.signal(each, self._signalled) for each in SIGNALS}
        woke = signal.set_wakeup_fd(-1)  # as it was
        signal.set_wakeup_fd(woke)
        self._guard, self._wakes = threading.current_thread(), socket.socketpair()
        for each in self._wakes:
            each.setblocking(False)
        try:
            yield
        finally:
            signal.set_wakeup_fd(woke)
            for each in self._wakes:
                each.close()
            for each, handler in before.items():
                signal.signal(each, handler)
            if self.signal is None:
                self._news.put(None)
            else:  # it is to end, and a thread that waits for input can keep it
                atexit.register(self._news.put, None)

    def _signalled(self, number: int, _frame: Any) -> None:
        if self.signal is not None:
            os._exit(128 + number)
        self.signal = number
        self.reason = f"on {signal.Signals(number).name}"
        self.stop()
        if self._breaks:
            raise KeyboardInterrupt

    def _watch(self) -> None:
        """Ends the process at the deadline, unless ``None`` comes first: it is over."""
        if (since := self._news.get()) is None:
            return
        while (left := since + self.within - monotonic()) > 0:
            try:
                if self._news.get(timeout=left) is None:
                    return
            except queue.Empty:
                break
        said = f"{self.name} hasn't stopped after {self.within:g} s: exiting"
        os.write(2, f"{self.line(said)}\n".encode())
        os._exit(1)


def _emptied(reads: socket.socket) -> None:
    with suppress(OSError):  # nothing is left in it
        reads.recv(4096)
