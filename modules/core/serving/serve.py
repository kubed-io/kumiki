"""``Serving``: the server and the workers of an app, until it is told to stop.

The command ``serve`` is that and nothing else, and the core brings it. An app that has
to do something before or after writes a command of its own around ``until_stopped``.
Being told to stop is being cancelled: it takes nothing new, finishes what it had begun,
and returns.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Coroutine
from contextvars import copy_context
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..container.container import _CALL, Container, _made
from ..container.limit import held
from ..container.moments import between
from ..errors import Missing, Unavailable, known, level_of
from ..interfaces import Server
from ..registry import registry
from ..registry.registry import provide
from ..registry.running import Worker, command
from ..registry.symbols import name_of
from ..run import Run
from .rounds import Rounds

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


def _failed(name: str, error: Exception, seen: set[type]) -> None:
    """Logs why a round failed: a bug with its traceback, and what was foreseen in a
    line, once for each class until a round works. Not by its text, which can have a
    counter in it."""
    foreseen = known(error)
    if not foreseen:
        log.exception("a round of the worker %s failed", name)
    for each in foreseen:
        again = type(each) in seen
        level = logging.DEBUG if again else level_of(each, logging.WARNING)
        seen.add(type(each))
        log.log(level, "a round of the worker %s failed", name, exc_info=each)


@provide
class Serving:
    """What an app serves, for a command that it writes itself:

        @command
        async def serve(serving: Serving, db: Db):
            await db.warm()
            await serving.until_stopped()
            await db.flush()

    The server is the app's own ``Server``, or the one that is installed. The workers
    are the app's. Workers alone serve too. None of it is built before it serves.
    """

    def __init__(self, container: Container, run: Run) -> None:
        self._container = container
        self._run = run
        self._begun = False
        self._server: Server | None = None
        self.rounds: list[Rounds] = []  # of each worker that runs, for ``Checks``
        self._answering: asyncio.Task[Any] | None = None
        self._tasks: dict[asyncio.Task[Any], str] = {}
        self._waits: list[asyncio.Task[Any]] = []
        self._over = asyncio.Event()

    async def until_stopped(self) -> None:
        """Serves until the app is told to stop, and what had begun is finished. When
        what it serves ends by itself, the app is told to stop.

        Then it returns, and what comes after it still runs, in the time that is left:
        ``Run.left()`` says how long. An error of what it serves comes out of it, and of
        the app too. Whoever needs something done in any case writes ``finally``.
        """
        run, failed = self._run, None
        if run.cancelled:
            return
        if self._begun:
            raise RuntimeError("an app serves once in a run, and it has begun already")
        self._begun = run.serves = True
        try:
            try:
                await self._go()
            except Exception as error:  # noqa: BLE001 - it comes out below
                failed = error
                run.stop(error, "an error ended it")
            else:
                run.stop(reason="what it served has ended")
            await asyncio.Event().wait()  # until this is cancelled
        except asyncio.CancelledError:
            if not run.heard():  # somebody else's, such as a timeout around it
                await self._cut()
                raise
        await self._finish()
        if failed is not None:
            raise failed

    async def _go(self) -> None:
        if self._run.told:  # before it came to this
            return
        box = self._container
        self._server = await box.get(Server) if box.knows(Server) else None
        workers = [await box.get(Worker, each) for each in box.names(Worker)]
        if registry.MARKED:
            from ..container.forgotten import forgotten

            if why := forgotten(box.meanings):
                log.warning("%s", why)
        if self._server is None and not workers:
            raise Missing(
                "there is nothing to serve: no server is installed or "
                "registered, and its file imports no @worker"
            )
        if self._run.told:  # while the server was built
            return
        self.rounds = [Rounds(each) for each in workers]
        if self._server is not None:
            self._answering = self._start("the server", self._server.serve())
        for each, rounds in zip(workers, self.rounds, strict=True):
            task = self._start(f"the worker {each.name}", self._go_round(each, rounds))
            if each.every is None:
                self._waits.append(task)
        self._say(workers)
        done, _ = await asyncio.wait(self._tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task.cancelled():
                raise RuntimeError(f"{self._tasks[task]} was cancelled")
            if (leaving := task.result()[1]) is not None:
                self._run.stop(leaving)  # a SystemExit, which would end the loop here

    def _say(self, workers: list[Worker]) -> None:
        """That it has started, and what it serves (RULE-75)."""
        if (logs := sys.modules.get("kubed.core.logs.setup")) is not None:
            logs.LOGS.take_off()  # what the server's library put up while it was built
        self._run.started = monotonic()
        serves = [name_of(type(self._server))] if self._server is not None else []
        serves += [f"the worker {each.name}" for each in workers]
        app = " ".join(filter(None, (self._run.name, self._run.version())))
        log.info("%s has started, and serves %s", app, ", ".join(serves))

    def _start(self, name: str, doing: Coroutine[Any, Any, None]) -> asyncio.Task[Any]:
        # Not in the command's own call, or two requests would share a transient.
        context = copy_context()
        context.run(_CALL.set, None)
        task = asyncio.create_task(held(doing), name=name, context=context)
        self._tasks[task] = name
        return task

    async def _go_round(self, worker: Worker, rounds: Rounds) -> None:
        """Round after round. One that fails is logged, and the next one comes. But when
        its needs can't be met at first, the app doesn't start, unless what is missing
        is only out of reach for now."""
        every, begun = worker.every, False
        seen: set[type] = set()  # errors foreseen since the last round that worked
        if callable(every):
            async with self._container.in_call():
                every = await self._container.call(every)
            if not isinstance(every, int | float) or not every > 0:
                raise ValueError(
                    f"every of the worker {worker.name} gave {every!r}, and not a "
                    "number of seconds above 0"
                )
        rounds.every = every or 0.0
        while not self._over.is_set():
            at, pause = monotonic(), 0.0
            rounds.begin()
            try:
                async with self._container.in_call():
                    asked = self._container._refuse_session
                    kwargs = await self._container._arguments(
                        worker.function, (), asked
                    )
                    begun = True
                    if self._run.told:  # while its needs were built
                        return
                    rounds.needs_met()
                    await between(
                        self._container,
                        lambda kwargs=kwargs: _made(worker.function, kwargs),
                        RoundStarting(worker.name),
                        lambda error=None: RoundEnded(worker.name, error),
                    )
                if rounds.failed:
                    said = "%s works again, after %d rounds"
                    log.info(said, worker.name, rounds.failed)
                rounds.end()
                seen.clear()
            except Exception as error:
                if not begun and not isinstance(error, Unavailable):
                    raise
                rounds.end(failed=True)
                _failed(worker.name, error, seen)
                pause = _AFTER_A_FAILURE
            if every is not None:
                pause = max(0.0, at + every - monotonic())
            try:
                async with asyncio.timeout(pause):
                    await self._over.wait()
            except TimeoutError:
                pass

    async def _cut(self) -> None:
        """Ends all of it now."""
        self._over.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=1)

    async def _finish(self) -> None:
        """What had begun is finished. Being cancelled again ends that."""
        if not self._tasks:
            return
        errors: list[Exception] = []
        self._over.set()
        for task in self._waits:
            task.cancel()
        try:
            await self._drained(errors)
        except asyncio.CancelledError:
            self._run.heard()
            errors.append(TimeoutError("what was being answered took too long to stop"))
            await self._cut()
        for task in self._tasks:
            if not task.done() or task.cancelled():
                continue
            error = task.exception() or task.result()[1]
            if isinstance(error, Exception) and error is not self._run.error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("serving", errors) if len(errors) > 1 else errors[0]

    async def _drained(self, errors: list[Exception]) -> None:
        if self._server is not None and self._answering and not self._answering.done():
            try:
                await self._server.stop()
            except Exception as error:  # noqa: BLE001 - the workers still finish
                errors.append(error)
                self._answering.cancel()  # it doesn't know that it has to end
        await asyncio.wait(self._tasks)


@command
async def serve(serving: Serving) -> None:
    """Runs the server and the workers until it is told to stop."""
    await serving.until_stopped()
