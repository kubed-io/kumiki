"""What works beside everything else until it is stopped (SYS-20)."""

from __future__ import annotations

import asyncio
import logging
import sys
import traceback
from abc import ABC, abstractmethod
from contextvars import Context, ContextVar
from typing import Any

from ..errors import KubedError, Unavailable, level_of
from ..run import APP

log = logging.getLogger("kubed.core")


class OfWorker(Unavailable):
    """Why a worker isn't doing its work. The log has the reason already."""


class Ended(OfWorker):
    """It has ended with an error."""


class Worker(ABC):
    """Works until somebody stops it. Whoever needs one starts it and stops it: nothing
    else does, and a process that ends while a worker runs ends with an error.

        @provide(symbol=Annotated[Worker, Label("follow")])
        class Follow(Worker):
            def __init__(self, hub: Hub): self.hub = hub
            async def work(self):
                async for each in self.hub.messages(): ...

    A class says what it does in ``work``, and here is the rest. ``@worker`` makes one
    that calls a function round after round.

    It belongs to the app and not to who started it. So it has nothing of theirs, such
    as their trace or what was built for their request, and it goes on without them.
    """

    name: str = "Worker"  # its class's, for one that has no label

    _task: asyncio.Task[Any] | None = None
    _called = ""  # in the log
    _told = False  # to stop
    _error: BaseException | None = None  # what it ended with
    _shown = False  # and whether that came out somewhere
    _awaited = False  # by somebody who raises that
    _waits_for: Worker | None = None  # that its own work has stopped
    _started_at: traceback.StackSummary | None = None

    def __init_subclass__(cls, **given: Any) -> None:
        super().__init_subclass__(**given)
        if "name" not in vars(cls):
            cls.name = cls.__name__

    @abstractmethod
    async def work(self) -> None:
        """Works until it is told to end. One that returns earlier has done all that it
        was for, and an error that it raises ends it."""

    def end(self) -> None:
        """Has ``work`` end. Unless a class says how it finishes what it has begun,
        ``work`` is cancelled."""
        self._cut()

    @property
    def running(self) -> bool:
        """Until ``work`` has ended, also when it is told to."""
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Starts it and doesn't wait for anything that it does. One that runs just goes
        on, and one that is being stopped starts again after that. What goes wrong later
        is in the log, and comes out of ``app.run``."""
        from ..container.limit import held

        while self.running:
            if not self._told:
                return
            if _WORKS.get() is self:
                raise RuntimeError(
                    f"the worker {self.name} was told to stop, and can't start again "
                    "from within before it has"
                )
            await self._ended()
        self._begin()
        self._told = self._shown = False
        self._error, self._started_at = None, _asker()

        async def works() -> Any:
            return await held(self.work())

        context, app = Context(), APP.get()
        self._called = self._name_in(app)
        context.run(_WORKS.set, self)
        context.run(APP.set, app)
        name = f"the worker {self._called}"
        self._task = asyncio.create_task(works(), name=name, context=context)
        self._task.add_done_callback(self._has_ended, context=context)
        log.info("the worker %s has started", self._called)

    async def stop(self) -> None:
        """Has it finish what it has begun, and returns when it has. One that doesn't
        run is left as it is. Whoever gives up waiting doesn't keep it from ending.

        From within its own work this tells it and doesn't wait, and so it is from
        within another worker's whose end this one waits for."""
        if not self.running:
            return
        if not self._told:
            self._told = True
            self.end()
        if (inside := _WORKS.get()) is None:
            await self._ended()
            return
        last: Worker = self
        while last is not inside and last._waits_for is not None:
            last = last._waits_for
        if last is not inside:  # or both would wait forever
            inside._waits_for = self
            try:
                await self._ended()
            finally:
                inside._waits_for = None

    def wrong(self) -> KubedError | None:
        """Why it isn't doing its work, or None when it is. ``Checks`` asks whether the
        app is ready by it, once it was started."""
        if self._error is None:
            return None
        return Ended("it has ended with an error, which is in the log")

    def not_yet(self) -> KubedError | None:
        """Why it is still starting, or None. ``Checks`` asks whether the app has
        started by it."""
        return None

    def _name_in(self, app: Any) -> str:
        """What ``Workers`` has it as, which is its label."""
        if app is None:
            return self.name
        from ..serving.workers import made_in

        there = made_in(app.container)
        return next((name for name, each in there if each is self), self.name)

    def _begin(self) -> None:  # noqa: B027 - most have nothing for it
        """What goes before it starts. When this raises, it doesn't."""

    async def _ended(self) -> None:
        if self._task is not None:
            await asyncio.wait([self._task])

    def _cut(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def _has_ended(self, task: asyncio.Task[Any]) -> None:
        error: BaseException | None = None
        if not task.cancelled():
            error = task.exception() or task.result()[1]
        elif not self._told:
            error = RuntimeError(f"the worker {self._called} was cancelled")
        if error is None:
            how = "has stopped" if self._told else "has ended by itself"
            log.info("the worker %s %s", self._called, how)
            return
        app = APP.get()
        if isinstance(error, SystemExit | KeyboardInterrupt) and app is not None:
            app._run.stop(error)  # in a task it would end the loop
            return
        self._error = error
        if not self._awaited:
            level = level_of(error, logging.ERROR)
            said = "the worker %s has ended with an error. It was started in %s"
            log.log(level, said, self._called, self.started_in(), exc_info=error)

    def started_in(self) -> str:
        """The function, the file and the line that started it."""
        if not self._started_at:
            return "nowhere"
        at = self._started_at[-1]
        return f"{at.name} ({at.filename}:{at.lineno})"


def _asker() -> traceback.StackSummary:
    """The line that called ``start``, or what of the core does it for somebody."""
    frame: Any = sys._getframe(1)
    while frame.f_back is not None:
        name = frame.f_globals.get("__name__") or ""
        if name.partition(".")[0] != "asyncio" and not _is_ours(name):
            break
        frame = frame.f_back
    frames = [(frame, frame.f_lineno)]
    return traceback.StackSummary.extract(iter(frames), lookup_lines=False)


def _is_ours(name: str) -> bool:
    return name.startswith("kubed.core.") and not name.startswith("kubed.core.tests")


# The worker that something is a part of the work of, which can't wait for its end.
_WORKS: ContextVar[Worker | None] = ContextVar("kubed_core_works", default=None)
