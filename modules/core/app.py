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
from contextlib import suppress
from datetime import timedelta
from enum import IntEnum
from importlib import import_module, metadata
from time import monotonic
from typing import Any, TypeVar

from . import serving  # noqa: F401 - what the core brings is registered there
from .container.container import Container
from .container.hooks import Stopping
from .container.limit import LIMIT, Limit, held
from .container.moments import also, collected
from .container.plain import package_of
from .errors import Invalid, KubedError, Missing, SetupError, known, level_of, more_of
from .interfaces import Server
from .logs import key  # noqa: F401 - the core's own key
from .plugins import Plugins
from .registry import registry
from .registry.inputs import Arguments, without_values
from .registry.plugin import Plugin
from .registry.running import (
    Command,
    CommandEnded,
    CommandStarting,
    Worker,
    classified,
    implied,
)
from .run import Run
from .usage import usage

P = TypeVar("P", bound=Plugin)

__all__ = [
    "App",
    "CommandEnded",
    "CommandStarting",
    "Exit",
]

log = logging.getLogger("kubed.core")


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

    Before the first command it loads every plugin that is installed. With ``autoload``
    off it loads none, and whatever decides calls ``load`` (RULE-91).
    """

    def __init__(
        self,
        name: str,
        *,
        file: str | None = None,
        stop_within: float = 25.0,
        autoload: bool = True,
        version: str | None = None,
    ) -> None:
        file = file or self._maker()
        if file != "__main__":
            import_module(file)
        self.name = name
        self.container = Container(name="app", app=_package_of(file))
        self.container.meanings.file = file
        if file != "__main__":
            registry.APPS.add(_package_of(file))
        self.container.provide(Container, self.container)
        self.plugins = Plugins(self.container)
        self.container.provide(Plugins, self.plugins)
        self.autoload = autoload
        self._version = version
        group = f"commands.{name.replace('-', '_')}.kubed.io"
        self.container.open_to(Command, group, classified, implied)
        self.container.open_to(Worker, None, classified)  # a plugin's start nothing
        self.container.open_to(Server, "servers.kubed.io", classified)
        self.stop_within = stop_within
        self._run: Run | None = None
        self._serves = False
        for each in type(self).__mro__:
            if issubclass(each, App):
                self.container.provide(each, self)

    def load(self, plugin: str | type[P]) -> P:
        """Loads one plugin, by the name that its package lists it under or by its
        class. Whatever has no app at hand needs the ``Plugins`` for it."""
        return self.plugins.load(plugin)

    def _maker(self) -> str:
        """The module that makes this, past the ``__init__`` of any subclass."""
        frame = sys._getframe(1)
        while frame.f_back and frame.f_locals.get("self") is self:
            frame = frame.f_back
        return frame.f_globals["__name__"]

    def run(self, *words: str, **given: Any) -> int:
        """Runs one command until it ends or is told to stop, and gives the exit code.

        ``words`` are the command's name and its arguments, as a person types them:
        ``app.run(*sys.argv[1:])``. What the container has of type ``Command`` with that
        name is called: the app's, one that a plugin names in the app's group, or the
        core's, as ``serve`` is. What is ``given`` goes before the command line, an env
        var and a default.

        With ``--help`` anywhere in it, nothing is run, and what the words lead to is
        explained. ``--version`` in place of a command prints the app's version alone.
        """
        if words[:1] == ("--version",):
            print(self.name, self.version)
            return Exit.OK
        flags = words[: words.index("--")] if "--" in words else words
        if "--help" in flags:
            self._load_plugins()
            left = [each for each in flags if each != "--help"]
            return self._until_stopped(lambda: self._helping(left))
        from .logs.setup import set_up, set_up_again  # which the two above don't need

        set_up(self.container, flags)
        self._load_plugins()
        set_up_again(self.container, flags)
        return self._until_stopped(lambda: self._running(words, given))

    def _load_plugins(self) -> None:
        if self.autoload:
            self.plugins.load_all()

    @property
    def version(self) -> str:
        """The version of the app: what it was made with, else what its package says in
        ``__version__`` or in its metadata."""
        package = self.container.meanings.app or ""
        version = self._version or getattr(
            sys.modules.get(package), "__version__", None
        )
        for name in (package.replace(".", "-"), self.name):
            if version is None and name:
                with suppress(metadata.PackageNotFoundError):
                    version = metadata.version(name)
        if version is None:
            raise SetupError(
                f"nothing says the version of {self.name}: install it, or make it with "
                "App(version=...)"
            )
        return version

    def _known_version(self) -> str | None:
        with suppress(SetupError):
            return self.version
        return None

    async def _helping(self, words: list[str]) -> int:
        from .container.forgotten import forgotten

        text, lost = await usage(self.container, self.name, words)
        if why := forgotten(self.container.meanings):
            print(f"{self.name}: {why}\n", file=sys.stderr)
        if lost is not None:
            print(f"{self.name}: there is no {lost!r} here\n", file=sys.stderr)
        print(text, file=sys.stderr if lost else sys.stdout)
        return Exit.INVALID if lost else Exit.OK

    def report(self, error: Exception) -> int:
        """Says what was foreseen to whoever runs the app, and gives its exit code: a
        line in the log of what serves, and plain text for whoever typed a command. A
        bug isn't for this, and goes on with its traceback."""
        if not isinstance(error, KubedError):
            raise error
        if self._serves:
            level = level_of(error, logging.ERROR)
            log.log(level, "%s ended", self.name, exc_info=error)
        else:
            from .logs.masks import masked

            said = "\n  ".join([f"{self.name}: {error}", *more_of(error)])
            print(masked(said), file=sys.stderr)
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
        self._run = run = Run(self.name, self.stop_within, self._known_version, _line)
        self.container.provide(Run, run)
        try:
            with run.guarded():
                return asyncio.run(self._life(run, what))
        finally:
            self._run, self._serves = None, run.serves
            run.told = True  # for what was left behind
            self.container.values.pop(Arguments, None)  # the line was for this run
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
        if run.serves and not ended:
            log.info("%s is stopping: %s", self.name, run.reason)
        if run.error is not None:
            errors.append(run.error)
        await collected(self.container.tell(Stopping()), errors)
        code = Exit.OK if run.signal is None else 128 + run.signal
        if running:
            run.cancelled, cut = True, False
            for part in (2, 4):  # to finish what it had begun, and then to give up
                if not running.done():
                    cut = part == 4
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
            elif run.serves and cut:
                errors.append(TimeoutError(f"{self.name} took too long to stop"))
            elif run.serves:  # and something around the serving was cancelled with it
                code = Exit.OK
            elif run.signal is None:
                code = Exit.FAILED
        await collected(self.container._close_all(), errors)
        if run.started is not None:
            log.info(
                "%s has stopped, after %.1f s. It had run for %s",
                *(self.name, monotonic() - run.stopping()),
                timedelta(seconds=round(run.stopping() - run.started)),
            )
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

    async def _running(self, words: tuple[str, ...], given: dict[str, Any]) -> int:
        box, failed = self.container, None
        line = Arguments(words)
        box.meanings.keys.take(line)  # they may stand before the command's name
        names = list(dict.fromkeys(n.partition(" ")[0] for n in box.names(Command)))
        name = line.left.pop(0) if line.left else line.word()
        if name not in names:
            was, name = name, box.meanings.followed(Command, name)
            if name == was:
                has = ", ".join(names) or "none"
                said = without_values([name])
                from .container.forgotten import forgotten

                said = f"there is no command {said!r}: it has {has}"
                raise Missing(". ".join(filter(None, (said, forgotten(box.meanings)))))
        box.values[Arguments] = line
        try:
            async with box.in_call():
                try:
                    command = await box.get(Command, name)
                    result = await command(**given)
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
        finally:
            box.warn_of_the_file()
        raise failed


def _package_of(file: str) -> str:
    if file == "__main__":  # python -m package, or a script
        spec = getattr(sys.modules["__main__"], "__spec__", None)
        file = spec.name if spec else file
    return package_of(file)


def _line(said: str) -> str:
    """As the log writes it, when that is set up."""
    setup = sys.modules.get("kubed.core.logs.setup")
    return setup.LOGS.line(said) if setup else said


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
