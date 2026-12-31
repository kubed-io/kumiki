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
from .container.limit import LIMIT, Limit, held
from .container.plain import package_of
from .errors import KubedError, Missing, known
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
    error: BaseException | None = None


@dataclass(frozen=True)
class RoundStarting:
    """A worker is about to go round. When a hook fails, the round has failed."""

    worker: str


@dataclass(frozen=True)
class RoundEnded:
    """A worker has gone round. ``error`` is why it failed."""

    worker: str
    error: BaseException | None = None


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
        for each in type(self).__mro__:
            if issubclass(each, App):
                self.provide(each, self)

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
        was built, so a main function can always end with it. What runs later isn't
        stopped by it."""
        if (run := self._run) is not None:
            run.stop()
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
            self.closing = False

    async def _life(self, run: _Run, what: _Runs | None) -> Any:
        """Runs ``what`` until it ends or is told to, and stops everything."""
        errors: list[BaseException] = []
        told = asyncio.create_task(run.told_to_stop())
        running = None
        if what and not run.told:
            running = asyncio.create_task(held(what.run()))
        try:
            if running:
                await asyncio.wait({told, running}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as cancelled:  # the loop itself is ending
            errors.append(cancelled)
        told.cancel()
        LIMIT.set(limit := Limit(self.stop_within, since=run.stopping()))
        self.stopping = True
        ended = running is not None and running.done()  # by itself
        if what and not ended:
            log.info("%s is stopping: %s", self.name, run.reason)
        await _collected(self.tell(Stopping()), errors)
        result = None
        if what:
            if running and not running.done():
                running.cancel()
                await asyncio.wait([running], timeout=limit.left() / 2)
            if running is None or not running.done():
                result = what.when_stopped(run)
            elif running.cancelled():
                result = what.when_stopped(run)
                if ended and not run.told:
                    said = f"{self.name} was cancelled by something that it ran"
                    errors.insert(0, RuntimeError(said))
            else:
                error = running.exception()
                if error is None:
                    result, error = running.result()
                if error is not None:
                    errors.insert(0 if ended else len(errors), error)
            errors += await what.finish(limit)
        await _collected(self._close_all(), errors)
        self.closing = True  # for a task that was left behind, until the loop has ended
        if not errors:
            return result
        first, *others = {id(error): error for error in errors}.values()
        for error in others:
            _also(self.name, error)
        raise first


def _also(name: str, error: BaseException) -> None:
    """For an error that came after the one that is raised."""
    log.error("%s: another error, after the first", name, exc_info=error)


def _report(name: str, error: Exception, seen: set[type]) -> None:
    """Logs why a round failed: a bug with its traceback, and what was foreseen in a
    line, once for each class until a round works. Not by its text, which can have a
    counter in it."""
    foreseen = known(error)
    if not foreseen:
        log.exception("a round of the worker %s failed", name)
    for each in foreseen:
        level = logging.DEBUG if type(each) in seen else logging.WARNING
        seen.add(type(each))
        log.log(level, "%s: %s", name, _in_full(each))


def _in_full(error: KubedError) -> str:
    """For who runs the app."""
    building = f"while building {error.building}" if error.building else None
    return "; ".join(each for each in (str(error), error.detail, building) if each)


async def _collected(step: Awaitable[Any], errors: list[BaseException]) -> None:
    try:
        await step
    except BaseException as error:  # noqa: BLE001 - the rest has to stop too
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
        self._news: queue.SimpleQueue[float | None] = queue.SimpleQueue()
        self._since: float | None = None

    async def told_to_stop(self) -> None:
        self._loop = asyncio.get_running_loop()
        if not self.told:
            await self._event.wait()

    async def still_on(self) -> None:
        """Goes no further once it was told to stop, and waits to be cancelled. A signal
        that came while the loop was held up is known here before the loop knows."""
        if self.told:
            await asyncio.Event().wait()

    def stop(self) -> None:
        self.told = True
        self.stopping()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._event.set)

    def stopping(self) -> float:
        """Starts the time that is left, once, and says when that was."""
        if self._since is None:
            self._since = monotonic()
            self._news.put(self._since)
        return self._since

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
            self._news.put(None)

    def _signalled(self, number: int, _frame: Any) -> None:
        if self.signal is not None:
            os._exit(128 + number)
        self.signal = number
        self.reason = f"on {signal.Signals(number).name}"
        self.stop()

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

    async def between(
        self,
        doing: Callable[[], Awaitable[Any]],
        starting: Any,
        ended: Callable[..., Any],
    ) -> Any:
        """What ``doing`` gives, between the two moments. Its error is the one that is
        raised, whatever a hook adds to it."""
        try:
            await self.app.tell(starting)
            result = await doing()
        except (Exception, SystemExit) as error:
            left_well = isinstance(error, SystemExit) and not error.code
            others: list[BaseException] = []
            telling = self.app.tell(ended() if left_well else ended(error))
            await _collected(telling, others)
            for other in others:
                _also(self.app.name, other)
            raise
        await self.app.tell(ended())
        return result


class _Executing(_Runs):
    """One command (SYS-9)."""

    def __init__(self, app: App, name: str) -> None:
        super().__init__(app)
        self.name = name

    async def run(self) -> int:
        function, failed = self._found(), None
        try:
            async with self.app.in_call():
                try:
                    result = await self._called(function)
                except BaseException as error:
                    failed = error
                    raise
        except SystemExit as leaving:
            return _left(leaving.code)
        except Exception as error:
            if failed is None or error is failed:
                raise
            _also(self.app.name, error)  # from closing what the command had
        else:
            return _exit_code(self.name, result)
        raise failed

    async def _called(self, function: Any) -> Any:
        app = self.app
        kwargs = await app._arguments(function, (), app._refuse_session)

        async def doing() -> Any:
            await app._run.still_on()
            return await _made(function, kwargs)

        return await self.between(
            doing,
            CommandStarting(self.name),
            lambda error=None: CommandEnded(self.name, error),
        )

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
            raise Missing(f"{self.app.name} has two commands {self.name!r}: {places}")
        if found:
            return found[0]
        if self.name in group.names:
            return group.get(self.name)
        names = ", ".join(sorted({*group.names, *(each.name for each in own)}))
        raise Missing(
            f"{self.app.name} has no command {self.name!r}: it has {names or 'none'}"
        )

    def when_stopped(self, run: _Run) -> int:
        return 1 if run.signal is None else 128 + run.signal


def _left(code: Any) -> int:
    """The exit code that Python gives for ``sys.exit(code)``."""
    if code is None or isinstance(code, int):
        return int(code or 0) & 0xFF
    print(code, file=sys.stderr, flush=True)
    return 1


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
        self.answering: asyncio.Task[Any] | None = None
        self.tasks: dict[asyncio.Task[Any], str] = {}
        self.waits: list[asyncio.Task[Any]] = []
        self.over = asyncio.Event()

    async def run(self) -> None:
        self.server = await self._found()
        workers = [
            each
            for each in running.WORKERS
            if each.live and self.app.meanings.of_the_app(each.module)
        ]
        if self.server is None and not workers:
            raise Missing(
                f"{self.app.name} has nothing to serve: no server is installed or "
                "registered, and its file imports no @worker"
            )
        await self.app._run.still_on()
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
                raise leaving

    def _start(self, name: str, doing: Coroutine[Any, Any, None]) -> asyncio.Task[Any]:
        task = asyncio.create_task(held(doing), name=name)
        self.tasks[task] = name
        return task

    async def _found(self) -> Server | None:
        if self.what is None and self.app.knows(Server):
            return await self.app.resolve(Server)
        servers = Group(SERVERS, base=Server)
        if self.what is None and len(servers.names) > 1:
            raise Missing(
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
        failed = 0  # rounds since the last one that worked
        seen: set[type] = set()  # and the errors that were foreseen in them
        if callable(every):
            async with self.app.in_call():
                every = await self.app.call(every)
            if not isinstance(every, int | float) or not every > 0:
                raise ValueError(
                    f"every of the worker {worker.name} gave {every!r}, and not a "
                    "number of seconds above 0"
                )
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
                if failed:
                    log.info("%s works again, after %d rounds", worker.name, failed)
                failed = 0
                seen.clear()
            except Exception as error:
                if not begun:
                    raise
                failed += 1
                _report(worker.name, error, seen)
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
        draining = self._drained(errors)
        await _collected(limit.run(draining, "what was being answered"), errors)
        for task in self.tasks:
            task.cancel()
        left = [task for task in self.tasks if not task.done()]
        if left:
            await asyncio.wait(left, timeout=limit.left() / 4)
        for task in self.tasks:
            if task.done() and not task.cancelled():
                error = task.exception() or task.result()[1]
                if error is not None:
                    errors.append(error)
        return errors

    async def _drained(self, errors: list[BaseException]) -> None:
        if self.server is not None and self.answering and not self.answering.done():
            try:
                await self.server.stop()
            except Exception as error:  # noqa: BLE001 - the workers still finish
                errors.append(error)
                self.answering.cancel()  # it doesn't know that it has to end
        await asyncio.wait(self.tasks)
