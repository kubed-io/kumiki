"""``App``: runs one app, and stops it (SYS-4).

    def main() -> int:
        app = App("asus-otel")
        try:
            return app.run("serve")
        except KubedError as error:
            return app.report(error)

It has a container, which is a tool that it uses, and isn't one. What runs is a command
that it gets out of there, and it knows none by name. A command ends by itself, by a
signal or by ``stop()``. Then ``Stopping`` is told, the command is cancelled and can
finish what it had begun, and everything that was built is closed, all of it within one
time limit. An error goes out to the main function, which is the app author's own.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from importlib import import_module
from typing import Annotated, Any

from . import commands  # noqa: F401 - what the core brings is registered there
from .container.container import Container, _made
from .container.hooks import Stopping
from .container.limit import LIMIT, Limit, held
from .container.moments import also, between, collected
from .container.plain import package_of
from .errors import Invalid, KubedError, Missing, SetupError, in_full, known, more_of
from .extensions import Group
from .registry import registry
from .registry.running import Command
from .registry.symbols import Label, label_of, type_of
from .run import Run

__all__ = [
    "App",
    "CommandEnded",
    "CommandStarting",
    "Exit",
]

log = logging.getLogger("kubed.core")


@dataclass(frozen=True)
class CommandStarting:
    """A command is about to run. When a hook fails, it doesn't."""

    command: str


@dataclass(frozen=True)
class CommandEnded:
    """A command has run. ``error`` is why it failed."""

    command: str
    error: BaseException | None = None


class Exit(IntEnum):
    """What an app tells whoever started it. A signal's is 128 and its number."""

    OK = 0  # it did what it was for
    FAILED = 1  # something went wrong on the way
    INVALID = 2  # what was asked, or how the app is set up, has to be changed


class App:
    """One app: its name, its file, and the ``container`` that they fill.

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
        self.name = name
        self.container = Container(name="app", app=_package_of(file))
        self.container.provide(Container, self.container)
        self.stop_within = stop_within
        self._run: Run | None = None
        self._serves = False
        for each in type(self).__mro__:
            if issubclass(each, App):
                self.container.provide(each, self)

    def _maker(self) -> str:
        """The module that makes this, past the ``__init__`` of any subclass."""
        frame = sys._getframe(1)
        while frame.f_back and frame.f_locals.get("self") is self:
            frame = frame.f_back
        return frame.f_globals["__name__"]

    def run(self, command: str, /, **arguments: Any) -> int:
        """Runs one command until it ends or is told to stop, and gives the exit code.

        ``command`` is the name that a ``@command`` has: the app's, one that a plugin
        names in the app's group, or the core's, as ``serve`` is. ``arguments`` are for
        those of its parameters that the container doesn't fill.
        """
        return self._until_stopped(lambda: self._running(command, arguments))

    def report(self, error: Exception) -> int:
        """Says what was foreseen to whoever runs the app, and gives its exit code: a
        line in the log of what serves, and plain text for whoever typed a command. A
        bug isn't for this, and goes on with its traceback."""
        if not isinstance(error, KubedError):
            raise error
        if self._serves:
            log.error("%s ended: %s", self.name, in_full(error))
        else:
            print(f"{self.name}: {error}", *more_of(error), sep="\n  ", file=sys.stderr)
        log.debug("%s", self.name, exc_info=error)
        wrong = isinstance(error, Invalid | SetupError)
        return Exit.INVALID if wrong else Exit.FAILED

    def stop(self) -> None:
        """Tells what runs to stop, from any thread. When nothing runs, it closes what
        was built, so a main function can always end with it. What runs later isn't
        stopped by it."""
        if (run := self._run) is not None:
            run.stop()
        elif self.container.built or self.container.sessions:
            self._until_stopped(None)

    def _until_stopped(self, what: Callable[[], Any] | None) -> int:
        if self._run is not None:
            raise RuntimeError(f"{self.name} is running already")
        self._run = run = Run(self.name, self.stop_within)
        self.container.provide(Run, run)
        try:
            with run.guarded():
                return asyncio.run(self._life(run, what))
        finally:
            self._run, self._serves = None, run.serves
            self.container.closing = False

    async def _life(self, run: Run, what: Any) -> int:
        """Runs ``what`` until it ends or is told to, and stops everything."""
        errors: list[BaseException] = []
        told = asyncio.create_task(run.told_to_stop())
        running = asyncio.create_task(held(what())) if what and not run.told else None
        try:
            if running:
                await asyncio.wait({told, running}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as cancelled:  # the loop itself is ending
            errors.append(cancelled)
        told.cancel()
        LIMIT.set(limit := Limit(self.stop_within, since=run.stopping()))
        self.container.stopping = True
        ended = running is not None and running.done()  # by itself
        if what and not ended:
            log.info("%s is stopping: %s", self.name, run.reason)
        if run.error is not None:
            errors.append(run.error)
        await collected(self.container.tell(Stopping()), errors)
        code = Exit.OK if run.signal is None else 128 + run.signal
        if running:
            for part in (2, 4):  # to finish what it had begun, and then to give up
                if not running.done():
                    running.cancel()
                    await asyncio.wait([running], timeout=limit.left() / part)
            if running.done() and not running.cancelled():
                error = running.exception()
                if error is None:
                    code, error = running.result()
                if error is not None:
                    errors.insert(0 if ended else len(errors), error)
            elif ended and not run.told:
                said = f"{self.name} was cancelled by something that it ran"
                errors.insert(0, RuntimeError(said))
            elif run.signal is None:
                code = Exit.FAILED
        await collected(self.container._close_all(), errors)
        # For a task that was left behind, until the loop has ended.
        self.container.closing = True
        if not errors:
            return code
        # What was foreseen comes out of its group, so that ``except`` finds its kind.
        apart = [each for error in errors for each in known(error) or [error]]
        first, *others = {id(error): error for error in apart}.values()
        for error in others:
            also(error)
        if isinstance(first, SystemExit):
            return _left(first.code)
        raise first

    async def _running(self, name: str, arguments: dict[str, Any]) -> int:
        function = (await self._command(name)).function
        box, failed = self.container, None
        try:
            async with box.in_call():
                try:
                    kwargs = await box._arguments(
                        function, (), box._refuse_session, given=arguments
                    )
                    if self._run is None or self._run.told:  # and the loop was held up
                        await asyncio.Event().wait()  # until this is cancelled
                    result = await between(
                        box,
                        lambda: _made(function, kwargs),
                        CommandStarting(name),
                        lambda error=None: CommandEnded(name, error),
                    )
                except BaseException as error:
                    failed = error
                    raise
        except SystemExit as leaving:
            return _left(leaving.code)
        except Exception as error:
            if failed is None or error is failed:
                raise
            also(error)  # from closing what the command had
        else:
            return _exit_code(result)
        raise failed

    async def _command(self, name: str) -> Command:
        """The container's ``Command`` with ``name`` for its label. The app's comes
        first, then what a plugin names in the app's group, and then the core's."""
        group = Group(f"commands.{self.name.replace('-', '_')}.kubed.io")
        meanings = self.container.meanings
        there = {
            label_of(each.given): each.module
            for each in list(registry.CLASSIFIERS)
            if each.live and type_of(each.given) is Command
        }
        own = {label for label, at in there.items() if meanings.of_the_app(at)}
        if name not in own and name in group.names:
            return Command(group.get(name), name)
        cores = {n for n, at in there.items() if at.startswith("kubed.core.")}
        if name in own | cores:
            return await self.container.resolve(Annotated[Command, Label(name)])
        names = ", ".join(sorted({*group.names, *own, *cores}))
        raise Missing(f"{self.name} has no command {name!r}: it has {names}")


def _package_of(file: str) -> str:
    if file == "__main__":  # python -m package, or a script
        spec = getattr(sys.modules["__main__"], "__spec__", None)
        file = spec.name if spec else file
    return package_of(file)


def _left(code: Any) -> int:
    """The exit code that Python gives for ``sys.exit(code)``."""
    if code is None or isinstance(code, int):
        return int(code or 0) & 0xFF
    print(code, file=sys.stderr, flush=True)
    return 1


def _exit_code(result: Any) -> int:
    """An ``Exit`` is the exit code. Whatever else a command returns is printed. So is
    a number, as it would be a surprise for ``count`` to fail with 21."""
    if result is None or isinstance(result, Exit):
        return result or Exit.OK
    if not isinstance(result, str):
        from pydantic_core import to_json

        result = to_json(result, indent=2).decode()
    print(result, flush=True)
    return Exit.OK
