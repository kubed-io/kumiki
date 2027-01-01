"""``serve``: runs the server and the workers until it is told to stop.

It is a command like any other, and the core brings it. An app that needs something else
registers a ``serve`` of its own. Being told to stop is being cancelled: it takes
nothing new, finishes what it had begun, and returns.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from contextvars import copy_context
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..container.container import _CALL, Container, _made
from ..container.limit import held
from ..container.moments import between
from ..errors import Missing, Unavailable, in_full, known
from ..interfaces import Server
from ..registry.running import Worker, command
from ..run import Run

log = logging.getLogger("kubed.core")

_AFTER_A_FAILURE = 1.0  # seconds, for a worker that keeps no time of its own


@dataclass(frozen=True)
class RoundStarting:
    """A worker is about to go round. When a hook fails, the round has failed."""

    worker: str


@dataclass(frozen=True)
class RoundEnded:
    """A worker has gone round. ``error`` is why it failed."""

    worker: str
    error: BaseException | None = None


@command
async def serve(container: Container, run: Run) -> None:
    """Runs the server and the workers until it is told to stop.

    The server is the app's own ``Server``, or the one that is installed. The workers
    are the app's. Workers alone serve too.
    """
    run.serves = True
    serving = _Serving(container, run)
    try:
        try:
            await serving.go()
        except Exception as error:  # noqa: BLE001 - it comes out when all has stopped
            run.stop(error)
        else:
            run.stop()
        await asyncio.Event().wait()  # until this is cancelled, as when it is told to
    except asyncio.CancelledError:
        if not run.told:
            raise
    await serving.finish()


def _failed(name: str, error: Exception, seen: set[type]) -> None:
    """Logs why a round failed: a bug with its traceback, and what was foreseen in a
    line, once for each class until a round works. Not by its text, which can have a
    counter in it."""
    foreseen = known(error)
    if not foreseen:
        log.exception("a round of the worker %s failed", name)
    for each in foreseen:
        level = logging.DEBUG if type(each) in seen else logging.WARNING
        seen.add(type(each))
        log.log(level, "%s: %s", name, in_full(each))


class _Serving:
    """The server and the workers, together."""

    def __init__(self, container: Container, run: Run) -> None:
        self.container = container
        self.run_ = run
        self.server: Server | None = None
        self.answering: asyncio.Task[Any] | None = None
        self.tasks: dict[asyncio.Task[Any], str] = {}
        self.waits: list[asyncio.Task[Any]] = []
        self.over = asyncio.Event()

    async def go(self) -> None:
        box = self.container
        self.server = await box.get(Server) if box.knows(Server) else None
        workers = [await box.get(Worker, each) for each in box.names(Worker)]
        if self.server is None and not workers:
            raise Missing(
                "there is nothing to serve: no server is installed or "
                "registered, and its file imports no @worker"
            )
        if self.run_.told:  # while the server was built
            return
        if self.server is not None:
            self.answering = self._start("the server", self.server.serve())
        for each in workers:
            task = self._start(f"the worker {each.name}", self._rounds(each))
            if each.every is None:
                self.waits.append(task)
        done, _ = await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task.cancelled():
                raise RuntimeError(f"{self.tasks[task]} was cancelled")
            if (leaving := task.result()[1]) is not None:
                self.run_.stop(leaving)  # a SystemExit, which would end the loop here

    def _start(self, name: str, doing: Coroutine[Any, Any, None]) -> asyncio.Task[Any]:
        # Not in the command's own call, or two requests would share a transient.
        context = copy_context()
        context.run(_CALL.set, None)
        task = asyncio.create_task(held(doing), name=name, context=context)
        self.tasks[task] = name
        return task

    async def _rounds(self, worker: Worker) -> None:
        """Round after round. One that fails is logged, and the next one comes. But when
        its needs can't be met at first, the app doesn't start, unless what is missing
        is only out of reach for now."""
        every, begun = worker.every, False
        failed = 0  # rounds since the last one that worked
        seen: set[type] = set()  # and the errors that were foreseen in them
        if callable(every):
            async with self.container.in_call():
                every = await self.container.call(every)
            if not isinstance(every, int | float) or not every > 0:
                raise ValueError(
                    f"every of the worker {worker.name} gave {every!r}, and not a "
                    "number of seconds above 0"
                )
        while not self.over.is_set():
            at, pause = monotonic(), 0.0
            try:
                async with self.container.in_call():
                    asked = self.container._refuse_session
                    kwargs = await self.container._arguments(worker.function, (), asked)
                    begun = True
                    if self.run_.told:  # while its needs were built
                        return
                    await between(
                        self.container,
                        lambda kwargs=kwargs: _made(worker.function, kwargs),
                        RoundStarting(worker.name),
                        lambda error=None: RoundEnded(worker.name, error),
                    )
                if failed:
                    log.info("%s works again, after %d rounds", worker.name, failed)
                failed = 0
                seen.clear()
            except Exception as error:
                if not begun and not isinstance(error, Unavailable):
                    raise
                failed += 1
                _failed(worker.name, error, seen)
                pause = _AFTER_A_FAILURE
            if every is not None:
                pause = max(0.0, at + every - monotonic())
            try:
                async with asyncio.timeout(pause):
                    await self.over.wait()
            except TimeoutError:
                pass

    async def finish(self) -> None:
        """What had begun is finished. Being cancelled again ends that."""
        if not self.tasks:
            return
        errors: list[Exception] = []
        self.over.set()
        for task in self.waits:
            task.cancel()
        try:
            await self._drained(errors)
        except asyncio.CancelledError:
            errors.append(TimeoutError("what was being answered took too long to stop"))
            for task in self.tasks:
                task.cancel()
            await asyncio.wait(self.tasks, timeout=1)
        for task in self.tasks:
            if not task.done() or task.cancelled():
                continue
            error = task.exception() or task.result()[1]
            if isinstance(error, Exception) and error is not self.run_.error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("serving", errors) if len(errors) > 1 else errors[0]

    async def _drained(self, errors: list[Exception]) -> None:
        if self.server is not None and self.answering and not self.answering.done():
            try:
                await self.server.stop()
            except Exception as error:  # noqa: BLE001 - the workers still finish
                errors.append(error)
                self.answering.cancel()  # it doesn't know that it has to end
        await asyncio.wait(self.tasks)
