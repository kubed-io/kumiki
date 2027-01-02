"""One run of an app: what tells it to stop, such as a signal."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from contextvars import Context, ContextVar
from typing import TYPE_CHECKING, Any, TypeVar

from .leaving import held, uncancelled

if TYPE_CHECKING:
    from .background import Background

T = TypeVar("T")

SIGNALS = (signal.SIGTERM, signal.SIGINT)

# The app that something runs in, for what has no container to ask, such as a worker
# that is started.
APP: ContextVar[Any] = ContextVar("kubed_core_app", default=None)


def of_the_app() -> Context:
    """A context that has the app, and nothing else of whoever asks for it."""
    context = Context()
    context.run(APP.set, APP.get())
    return context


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
        # What goes on beside the commands, or has ended with an error that came out
        # nowhere yet.
        self.beside: list[Background] = []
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
        self._task: asyncio.Task[Any] | None = None  # that the command runs in
        self._ends = False  # what runs in it is the end of something
        self._goes_on: asyncio.Future[None] | None = None  # that it isn't any more
        self._wakes: tuple[socket.socket, socket.socket] | None = None

    @contextmanager
    def one(self, *, signals: bool) -> Iterator[None]:
        """One command, from nothing. ``signals`` is whether they are the app's, and so
        is the loop then."""
        self._begin()
        self.going = True
        try:
            with self._guarded() if signals else nullcontext():
                yield
        finally:
            self.going = False
            # For what was left behind, unless the loop goes on, and that with it.
            self.told = signals

    async def told_to_stop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._let_signals_wake(self._loop)
        if not self.told:
            await self._event.wait()

    async def until_it_can_be_cut(self, task: asyncio.Task[Any]) -> None:
        """Until what runs in ``task`` is no ending, or is over. An ending has nothing
        to be told: it does already what it would be told to."""
        while self._ends and not task.done():
            self._goes_on = asyncio.get_running_loop().create_future()
            waits = {task, self._goes_on}
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)

    def runs_in(self, task: asyncio.Task[Any]) -> None:
        self._task = task

    @contextmanager
    def ends(self, ends: bool) -> Iterator[None]:
        """Whether what runs in this is the end of something, as a hook after a command
        is, and a command that such a hook calls isn't. What runs in another task than
        the command, such as a request, is never cut by a stop of the app."""
        if self._task is None or asyncio.current_task() is not self._task:
            yield
            return
        before = self._ends
        self._set_ends(ends)
        try:
            yield
        finally:
            self._set_ends(before)

    def _set_ends(self, ends: bool) -> None:
        self._ends = ends
        if not ends and self._goes_on is not None and not self._goes_on.done():
            self._goes_on.set_result(None)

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

    async def hold(self, what: Callable[[], Awaitable[Any]]) -> None:
        """For a command that is there to go on. Runs ``what`` until the app is told to
        stop, which ends it, and returns. So whoever calls this goes on to finish what
        was begun:

            await run.hold(self.listen)
            await self.finish()

        When ``what`` ends by itself, the app is told to stop. An error of it comes out
        of this, and out of the run."""
        failed: Exception | None = None
        try:
            with self.ends(False):
                await self.catch_up()
                if self.cancelled:  # before it came to this
                    return
                try:
                    await what()
                except Exception as error:  # noqa: BLE001 - it comes out below
                    failed = error
                    self.stop(error, "an error ended it")
                else:
                    self.stop(reason="what it served has ended")
                await self.catch_up()
        except asyncio.CancelledError:
            if not self.heard():  # somebody else's, such as a timeout around it
                raise
        if failed is not None:
            raise failed

    async def finish(self, what: Awaitable[T]) -> T:
        """What ``what`` gives, which is the end of something: when the app is told to
        stop meanwhile, that is what it does already, and this goes on for as long as it
        takes. Whoever gives up waiting, as a timeout does, cuts it off."""
        ending = asyncio.create_task(held(what))
        was = self.cancelled
        while not ending.done():
            try:
                await asyncio.wait([ending])
            except asyncio.CancelledError:
                if not was and self.heard():
                    was = True
                    continue
                ending.cancel()
                await asyncio.wait([ending])
                raise
        result, leaving = ending.result()
        if leaving is not None:
            raise leaving
        return result

    def unseen(self) -> list[BaseException]:
        """What something beside the commands has ended with and has come out nowhere
        but in the log, once."""
        ended = [each for each in self.beside if not each.running]
        found = [each.error for each in ended if each.error and not each.shown]
        for each in ended:
            each.shown = True
            self.beside.remove(each)
        return found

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
