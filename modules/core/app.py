"""``App``: one app's container, and what runs it (SYS-4).

    def main() -> None:
        app = App("asus-otel")
        try:
            app.serve()
        finally:
            app.stop()

Whatever runs ends the same way: by itself, by a signal or by ``stop()``. Then
``Stopping`` is told, a server and a worker finish what they had begun, a command is
cancelled, and everything that was built is closed, all of it within one time limit.
"""

from __future__ import annotations

import asyncio
import logging
import os
import queue
import signal
import sys
import threading
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import import_module
from time import monotonic
from typing import Any

from .container.container import Container, _made
from .container.hooks import Stopping
from .container.limit import LIMIT, Limit
from .container.plain import package_of
from .extensions import Group, Implementations
from .interfaces import Server
from .registry import running
from .registry.symbols import place_of

__all__ = [
    "App",
    "CommandEnded",
    "CommandStarting",
    "RoundEnded",
    "RoundStarting",
]

log = logging.getLogger("kubed.core")

SERVERS = "servers.kubed.io"
SIGNALS = (signal.SIGTERM, signal.SIGINT)
_AFTER_A_FAILURE = 1.0  # seconds, for a worker that keeps no time of its own


@dataclass(frozen=True)
class CommandStarting:
    """A command is about to run. When a hook fails, it doesn't."""

    command: str


@dataclass(frozen=True)
class CommandEnded:
    """A command has run. ``error`` is why it failed."""

    command: str
    error: Exception | None = None


@dataclass(frozen=True)
class RoundStarting:
    """A worker is about to go round. When a hook fails, the round has failed."""

    worker: str


@dataclass(frozen=True)
class RoundEnded:
    """A worker has gone round. ``error`` is why it failed."""

    worker: str
    error: Exception | None = None


class App(Container):
    """The container of one app, with its name and its file.

    ``file`` is the module that imports whatever the app registers, and it is loaded
    before anything is built (RULE-34). It is the one that makes the app, unless it is
    named here. What is registered in its package replaces a plugin's.

    ``stop_within`` is the seconds from being told to stop until the process ends,
    whatever hangs (RULE-46). It is less than the 30 that Kubernetes gives.
    """

    def __init__(
        self, name: str, *, file: str | None = None, stop_within: float = 25.0
    ) -> None:
        file = file or self._maker()
        if file != "__main__":
            import_module(file)
        super().__init__(name="app", app=_package_of(file))
        self.name = name
        self.stop_within = stop_within
        self._run: _Run | None = None
        self.provide(App, self)

    def _maker(self) -> str:
        """The module that makes this, past the ``__init__`` of any subclass."""
        frame = sys._getframe(1)
        while frame.f_back and frame.f_locals.get("self") is self:
            frame = frame.f_back
        return frame.f_globals["__name__"]

    def serve(self, what: str | None = None) -> None:
        """Runs the server and every ``@worker`` of the app until told to stop.

        The server is the app's own ``Server``, or the one that is installed. ``what``
        names one, such as ``http``, when several are. Workers alone serve too.
        """
        self._until_stopped(_Serving(self, what))

    def exec(self, command: str) -> int:
        """Runs one ``@command`` of the app, or of a plugin's, and gives the exit code.
        No server and no worker is started (RULE-20)."""
        return self._until_stopped(_Executing(self, command))

    def stop(self) -> None:
        """Tells what runs to stop, from any thread. When nothing runs, it closes what
        was built, so a main function can always end with it."""
        if self._run is not None:
            self._run.stop()
        elif self.built or self.sessions:
            self._until_stopped(None)

    def _until_stopped(self, what: _Runs | None) -> Any:
        if self._run is not None:
            raise RuntimeError(f"{self.name} is running already")
        self._run = run = _Run(self.name, self.stop_within)
        try:
            with run.guarded():
                return asyncio.run(self._life(run, what))
        finally:
            self._run = None

    async def _life(self, run: _Run, what: _Runs | None) -> Any:
        """Runs ``what`` until it ends or is told to, and stops everything."""
        errors: list[BaseException] = []
        told = asyncio.create_task(run.told_to_stop())
        running = asyncio.create_task(what.run()) if what else None
        try:
            if running:
                await asyncio.wait({told, running}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as cancelled:  # the loop itself is ending
            errors.append(cancelled)
        told.cancel()
        run.stopping()
        LIMIT.set(limit := Limit(self.stop_within))
        self.stopping = True
        if running and not running.done():
            log.info("%s is stopping: %s", self.name, run.reason)
        await _collected(self.tell(Stopping()), errors)
        result = None
        if what and running:
            if not running.done():
                running.cancel()
                await asyncio.wait([running], timeout=limit.left() / 2)
            if not running.done() or running.cancelled():
                result = what.when_stopped(run)
            elif (error := running.exception()) is not None:
                errors.insert(0, error)
            else:
                result = running.result()
            errors += await what.finish(limit)
        await _collected(self._close_all(), errors)
        if not errors:
            return result
        first, *others = dict.fromkeys(errors)
        for error in others:
            log.error("%s failed to stop cleanly", self.name, exc_info=error)
        raise first


async def _collected(step: Awaitable[Any], errors: list[BaseException]) -> None:
    try:
        await step
    except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001 - the rest stops
        errors.append(error)


def _package_of(file: str) -> str:
    if file == "__main__":  # python -m package, or a script
        spec = getattr(sys.modules["__main__"], "__spec__", None)
        file = spec.name if spec else file
    return package_of(file)


class _Run:
    """One use of an app: whether it was told to stop, and the end that it must have.

    A signal can come before there is a loop, and while the loop is held up. So what
    ends the process is a thread, which is told through a queue, as that is safe in a
    signal's handler.
    """

    def __init__(self, name: str, within: float) -> None:
        self.name = name
        self.within = within
        self.told = False
        self.signal: int | None = None
        self.reason = "it was told to"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event = asyncio.Event()
        self._news: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._said = False

    async def told_to_stop(self) -> None:
        self._loop = asyncio.get_running_loop()
        if not self.told:
            await self._event.wait()

    def stop(self) -> None:
        self.told = True
        self.stopping()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._event.set)

    def stopping(self) -> None:
        """Starts the time that is left."""
        if not self._said:
            self._said = True
            self._news.put("stopping")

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
        try:
            yield
        finally:
            for each, handler in before.items():
                signal.signal(each, handler)
            self._news.put("over")

    def _signalled(self, number: int, _frame: Any) -> None:
        if self.signal is not None:
            os._exit(128 + number)
        self.signal = number
        self.reason = f"on {signal.Signals(number).name}"
        self.stop()

    def _watch(self) -> None:
        if self._news.get() == "over":
            return
        try:
            self._news.get(timeout=self.within)
        except queue.Empty:
            said = f"{self.name} hasn't stopped after {self.within:g} s: exiting\n"
            os.write(2, said.encode())
            os._exit(1)


class _Runs:
    """What an app does between being opened and being closed."""

    def __init__(self, app: App) -> None:
        self.app = app

    async def run(self) -> Any:
        raise NotImplementedError

    async def finish(self, limit: Limit) -> list[BaseException]:
        """Ends what is still going on, once ``Stopping`` was told. Gives its errors."""
        return []

    def when_stopped(self, run: _Run) -> Any:
        """The result when it was told to stop."""

    async def once(
        self, function: Any, starting: Any, ended: Callable[..., Any]
    ) -> Any:
        """``function``'s result, between the two moments. Its needs are there first."""
        kwargs = await self.app._arguments(function, (), self.app._refuse_session)
        return await self.between(lambda: _made(function, kwargs), starting, ended)

    async def between(
        self,
        doing: Callable[[], Awaitable[Any]],
        starting: Any,
        ended: Callable[..., Any],
    ) -> Any:
        try:
            await self.app.tell(starting)
            result = await doing()
        except Exception as error:
            await self.app.tell(ended(error))
            raise
        await self.app.tell(ended())
        return result


class _Executing(_Runs):
    """One command (SYS-9)."""

    def __init__(self, app: App, name: str) -> None:
        super().__init__(app)
        self.name = name

    async def run(self) -> int:
        function = self._found()
        try:
            async with self.app.in_call():
                result = await self.once(
                    function,
                    CommandStarting(self.name),
                    lambda error=None: CommandEnded(self.name, error),
                )
        except SystemExit as leaving:  # asyncio would end the loop, with nothing closed
            result = 0 if leaving.code is None else leaving.code
            if not isinstance(result, int):
                print(result, file=sys.stderr, flush=True)
                result = 1
        return _exit_code(self.name, result)

    def _found(self) -> Any:
        group = Group(f"commands.{self.app.name.replace('-', '_')}.kubed.io")
        own = [
            each
            for each in running.COMMANDS
            if each.live and self.app.meanings.of_the_app(each.module)
        ]
        found = [each.function for each in own if each.name == self.name]
        if len(found) > 1:
            places = " and ".join(place_of(each) for each in found)
            raise LookupError(
                f"{self.app.name} has two commands {self.name!r}: {places}"
            )
        if found:
            return found[0]
        if self.name in group.names:
            return group.get(self.name)
        names = ", ".join(sorted({*group.names, *(each.name for each in own)}))
        raise LookupError(
            f"{self.app.name} has no command {self.name!r}: it has {names or 'none'}"
        )

    def when_stopped(self, run: _Run) -> int:
        return 1 if run.signal is None else 128 + run.signal


def _exit_code(name: str, result: Any) -> int:
    if result is None:
        return 0
    if isinstance(result, int) and not isinstance(result, bool):
        if not 0 <= result <= 255:
            raise ValueError(f"{name} returned {result}: an exit code is 0 to 255")
        return result
    if not isinstance(result, str):
        from pydantic_core import to_json

        result = to_json(result, indent=2).decode()
    print(result, flush=True)
    return 0


class _Serving(_Runs):
    """The server and the workers, together."""

    def __init__(self, app: App, what: str | None) -> None:
        super().__init__(app)
        self.what = what
        self.server: Server | None = None
        self.answering: asyncio.Task[None] | None = None
        self.tasks: dict[asyncio.Task[None], str] = {}
        self.waits: list[asyncio.Task[None]] = []
        self.over = asyncio.Event()

    async def run(self) -> None:
        self.server = await self._found()
        workers = [
            each
            for each in running.WORKERS
            if each.live and self.app.meanings.of_the_app(each.module)
        ]
        if self.server is None and not workers:
            raise LookupError(
                f"{self.app.name} has nothing to serve: no server is installed or "
                "registered, and its file imports no @worker"
            )
        if self.app.stopping:  # it was told to while the server was built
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
            task.result()

    def _start(self, name: str, doing: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(doing, name=name)
        self.tasks[task] = name
        return task

    async def _found(self) -> Server | None:
        if self.what is None and self.app.knows(Server):
            return await self.app.resolve(Server)
        servers = Group(SERVERS, base=Server)
        if self.what is None and len(servers.names) > 1:
            raise LookupError(
                f"{self.app.name} can serve {' or '.join(servers.names)}: name one, as "
                f"in app.serve({servers.names[0]!r}), or register a Server"
            )
        if self.what is None and not servers.names:
            return None
        named = self.what or servers.names[0]
        return await Implementations[Server](servers, self.app).load(named)

    async def _rounds(self, worker: running.Worker) -> None:
        """Round after round. One that fails is logged, and the next one comes. But when
        its needs can't be met at first, the app doesn't start."""
        every, begun = worker.every, False
        if callable(every):
            every = await self.app.call(every)
        while not self.over.is_set():
            at, pause = monotonic(), 0.0
            try:
                async with self.app.in_call():
                    asked = self.app._refuse_session
                    kwargs = await self.app._arguments(worker.function, (), asked)
                    begun = True
                    await self.between(
                        lambda kwargs=kwargs: _made(worker.function, kwargs),
                        RoundStarting(worker.name),
                        lambda error=None: RoundEnded(worker.name, error),
                    )
            except Exception:
                if not begun:
                    raise
                log.exception("a round of the worker %s failed", worker.name)
                pause = _AFTER_A_FAILURE
            if every is not None:
                pause = max(0.0, at + every - monotonic())
            try:
                async with asyncio.timeout(pause):
                    await self.over.wait()
            except TimeoutError:
                pass

    async def finish(self, limit: Limit) -> list[BaseException]:
        if not self.tasks:
            return []
        errors: list[BaseException] = []
        self.over.set()
        for task in self.waits:
            task.cancel()
        await _collected(limit.run(self._drained(), "what was being answered"), errors)
        for task in self.tasks:
            task.cancel()
        left = [task for task in self.tasks if not task.done()]
        if left:
            await asyncio.wait(left, timeout=limit.left() / 4)
        for task in self.tasks:
            if task.done() and not task.cancelled() and (error := task.exception()):
                errors.append(error)
        return errors

    async def _drained(self) -> None:
        if self.server is not None and self.answering and not self.answering.done():
            await self.server.stop()
        await asyncio.wait(self.tasks)
