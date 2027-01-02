"""What works beside everything else until it is stopped (SYS-20)."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable
from contextvars import ContextVar
from typing import Any

from ..background import Background
from ..errors import KubedError, Unavailable
from ..run import APP
from ..waiting import beside, never_awaited_in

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

    _last: Background | None = None  # its work, since it was last started
    _waits_for: Worker | None = None  # that its own work has stopped

    def __init_subclass__(cls, **given: Any) -> None:
        super().__init_subclass__(**given)
        if "name" not in vars(cls):
            cls.name = cls.__name__
        never_awaited_in(cls, "end", "wrong", "not_yet")

    @abstractmethod
    def work(self) -> Awaitable[None] | None:
        """Works until it is told to end. One that returns earlier has done all that it
        was for, and an error that it raises ends it.

        One that isn't async has a thread for it, which can't be cancelled. So ``end``
        says to it in some way that it is to return, as by a ``threading.Event``."""

    def end(self) -> None:
        """Has ``work`` end. Unless a class says how it finishes what it has begun,
        ``work`` is cancelled."""
        self._cut()

    @property
    def running(self) -> bool:
        """Until ``work`` has ended, also when it is told to."""
        return self._last is not None and self._last.running

    async def start(self) -> None:
        """Starts it and doesn't wait for anything that it does. One that runs just goes
        on, and one that is being stopped starts again after that. What goes wrong later
        is in the log, and comes out of ``app.run``."""
        while self._last is not None and self._last.running:
            if not self._last.told:
                return
            if _WORKS.get() is self:
                raise RuntimeError(
                    f"the worker {self.name} was told to stop, and can't start again "
                    "from within before it has"
                )
            await self._ended()
        self._begin()

        how = (
            "`await workers.stop_all()`, with `workers: Workers`, in a command that "
            "its main function runs last, or in a hook"
        )
        name = self._name_in(APP.get())

        async def works() -> None:
            _WORKS.set(self)
            await beside(self.work, f"the worker {name}")

        self._last = Background(works, "worker", name, stop=how, ended=self._has_ended)
        log.info("%s has started", self._last.says)

    async def stop(self) -> None:
        """Has it finish what it has begun, and returns when it has. One that doesn't
        run is left as it is. Whoever gives up waiting doesn't keep it from ending.

        From within its own work this tells it and doesn't wait, and so it is from
        within another worker's whose end this one waits for."""
        if self._last is None or not self._last.running:
            return
        if not self._last.told:
            self._last.told = True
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

    @property
    def _error(self) -> BaseException | None:
        """What it ended with, until it is started again."""
        return self._last.error if self._last is not None else None

    async def _ended(self) -> None:
        if self._last is not None:
            await asyncio.wait([self._last.task])

    def _cut(self) -> None:
        if self._last is not None:
            self._last.task.cancel()

    def _has_ended(self, error: BaseException | None) -> None:
        if (last := self._last) is not None and error is None:
            how = "has stopped" if last.told else "has ended by itself"
            log.info("%s %s", last.says, how)


# The worker that something is a part of the work of, which can't wait for its end.
_WORKS: ContextVar[Worker | None] = ContextVar("kubed_core_works", default=None)
