"""``App``: runs the commands of one app (SYS-4).

    def main() -> int:
        app = App("asus-otel")
        try:
            return app.run(*sys.argv[1:])
        except KubedError as error:
            return app.report(error)

It has a container, which is a tool that it uses, and isn't one. What runs is a command
that it gets out of there, and it knows none by name. A command ends by itself, or is
told to by a signal or by ``Run.stop``, which cancel it once and let it finish what it
had begun, for as long as that takes. The hooks after it run then. An error goes out to
the main function, which is the app author's own.

A run is like a line in a shell. It closes nothing, and what the command has built or
started is there for the next one: the same client, the same worker. They share one
event loop, which stands still between two runs. An app that has something to end has a
command of its own for that, by any name, and its main function runs it.
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import os
import sys
import threading
import weakref
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from contextvars import copy_context
from enum import IntEnum
from importlib import import_module, metadata
from typing import Any, TypeVar

# What the core brings is there.
from . import parsers, principal, references, serving  # noqa: F401
from .container.container import Container
from .container.plain import package_of
from .errors import (
    Invalid,
    KubedError,
    Missing,
    SetupError,
    known,
    level_of,
    more_of,
)
from .interfaces import ConfigService, Worker
from .leaving import held
from .logs import section
from .modules import Modules
from .registry import registry
from .registry.given import AppArguments
from .registry.inputs import HELP, Arguments, is_flag, without_values
from .registry.module import KubedModule
from .registry.running import (
    Command,
    implied,
    name_in,
)
from .run import APP, Run
from .usage import usage

M = TypeVar("M", bound=KubedModule)

__all__ = ["App", "Exit"]

log = logging.getLogger("kubed.core")

# Seconds for what others have registered with atexit, when something was left running.
# The process is ended before Python has waited for its threads, and what counts on that
# may never return, such as the end of a pool of processes.
_AT_THE_END = 5.0


class Exit(IntEnum):
    """What an app tells whoever started it. A signal's is 128 and its number."""

    OK = 0  # it did what it was for
    FAILED = 1  # something went wrong on the way
    INVALID = 2  # what was asked, or how the app is set up, has to be changed


class App:
    """One app: its name, its file, and the ``container`` that they fill.

    ``file`` is what imports whatever the app registers, and it is loaded
    before anything is built (RULE-34). It is the one that makes the app, unless it is
    named here. What is registered in its package replaces a module's.

    Before the first command it loads every module that is installed. With ``autoload``
    off it loads none, and whatever decides calls ``load`` (RULE-91).

    ``args`` is what the app was started with: by default the arguments of the process,
    as for ``argparse``. The flags of settings among them count for ``app.config``
    and for whatever it runs. A test gives its own, or ``args=[]``, since those of the
    process are pytest's.
    """

    def __init__(
        self,
        name: str,
        *,
        file: str | None = None,
        autoload: bool = True,
        version: str | None = None,
        args: Sequence[str] | None = None,
    ) -> None:
        if isinstance(args, str):
            raise TypeError("args is a list of words, as sys.argv[1:] is")
        file = file or self._maker()
        if file != "__main__":
            import_module(file)
        self.name = name
        self.container = Container(name="app", app=_package_of(file))
        self.container.meanings.file = file
        if file != "__main__":
            registry.APPS.add(_package_of(file))
        self.container.provide(Container, self.container)
        self.modules = Modules(self.container)
        self.container.provide(Modules, self.modules)
        self._args = AppArguments(sys.argv[1:] if args is None else args)
        self._args.explain = self._explain
        self.container.provide(AppArguments, self._args)
        self.autoload = autoload
        self._version = version
        self.container.restrict(Command, implies=implied)
        self.container.restrict(Worker)
        self._run = Run(name, self._known_version)
        self.container.provide(Run, self._run)
        self._runner: asyncio.Runner | None = None
        self._drop: Any = None
        self._watched = False
        self._explained = False  # since the app was started with --help
        self._is_ready = False  # its logging is set up, and its modules are loaded
        for each in type(self).__mro__:
            if issubclass(each, App):
                self.container.provide(each, self)

    def load(self, module: str | type[M]) -> M:
        """Loads one module, by the name that its package lists it under or by its
        class. Whatever has no app at hand needs the ``Modules`` for it."""
        return self.modules.load(module)

    def _maker(self) -> str:
        """The file that makes this, past the ``__init__`` of any subclass."""
        frame = sys._getframe(1)
        while frame.f_back and frame.f_locals.get("self") is self:
            frame = frame.f_back
        return frame.f_globals["__name__"]

    def run(self, *words: str | Callable[..., Any], **given: Any) -> int:
        """Runs one command until it ends or is told to stop, and gives the exit code.

        ``words`` are the command's name and its arguments, as a person types them:
        ``app.run(*sys.argv[1:])``. What has ``@command`` can stand for its name:
        ``app.run(hello)``. What the container has of type ``Command`` with that
        name is called: the app's, one of a module that is loaded, or the core's. What
        is ``given`` goes before the command line, an env var and a default. A flag of a
        setting counts from the app's own ``args`` too, after those in ``words``.

        With ``--help`` or ``-h`` anywhere in it, nothing is run, and what the words
        lead to is explained. When the app was started with it, and it isn't in
        ``words``, what the app can be started with is. ``--version`` in place of a
        command prints the app's version alone.

        This has an event loop and the signals. Where a loop runs already, it is
        ``run_async``.
        """
        if (what := self._asked_for(words, given, in_a_loop=False)) is None:
            return Exit.OK
        with self._one(signals=True):
            return self._the_runner().run(self._life(what), context=copy_context())

    async def run_async(self, *words: str | Callable[..., Any], **given: Any) -> int:
        """``run`` for code that is in an event loop already, such as a notebook, a test
        or another app:

            code = await app.run_async("check")

        The loop and the signals are of whoever has them. So a command that holds ends
        by ``run.stop()``, or when this is cancelled, and finishes what it had begun
        either way. What it has started goes on in that loop, until somebody stops it.
        """
        if (what := self._asked_for(words, given, in_a_loop=True)) is None:
            return Exit.OK
        with self._one(signals=False):
            # In a task of its own, or whoever calls this had the app in their context.
            async def life() -> tuple[Any, BaseException | None]:
                return await held(self._life(what))

            code, leaving = await asyncio.create_task(life(), context=copy_context())
        if leaving is not None:
            raise leaving
        return code

    def _asked_for(
        self, words: tuple[Any, ...], given: dict[str, Any], *, in_a_loop: bool
    ) -> Callable[[], Awaitable[int]] | None:
        """What is to be run, and the app is ready for it. None when something was only
        to be said, which is done."""
        if self._run.going:
            raise RuntimeError(f"{self.name} is running already")
        if not in_a_loop and _in_a_loop():
            raise RuntimeError(
                f"app.run has an event loop of its own, and one runs here already: "
                f"await app.run_async(...) runs a command of {self.name} in that"
            )
        if words and not isinstance(words[0], str):
            if not self._is_ready:
                self._get_ready(())  # a module may have it
            name = name_in(self.container.meanings, words[0])
            words = (*name.split(), *words[1:])
        if words[:1] == ("--version",):
            print(self.name, self.version)
            return None
        flags = words[: words.index("--")] if "--" in words else words
        if any(each in HELP for each in flags):
            self._load_modules()
            left = [each for each in flags if each not in HELP]
            return lambda: self._helping(left)
        if self._args.help and self._explains(words):
            return None
        self._get_ready(flags)
        return lambda: self._running(words, given)

    @contextmanager
    def _one(self, *, signals: bool) -> Iterator[None]:
        try:
            with self._run.one(signals=signals):
                yield
        finally:
            self.container.values.pop(Arguments, None)  # the line was for this command
            self._look_after()

    def _explains(self, words: Sequence[str]) -> bool:
        """Says once what the app can be started with, when somebody asks for that. With
        a word that the config doesn't take, they ask about a command, and the main
        function has to hand the line to it."""
        from .usage import usage_of_the_app

        self._load_modules()
        self._the_config().parse_known()
        if not is_flag((self._args.unused() or ["-x"])[0]):
            return False
        if not self._explained:
            self._explained = True
            print(usage_of_the_app(self.container, self.name, words))
        return True

    def _explain(self) -> None:
        """For whoever asks the config something that it can't say: who asks how the app
        is started doesn't know yet what it needs."""
        if self._args.help and self._explains(()):
            raise SystemExit(Exit.OK)

    @property
    def config(self) -> ConfigService:
        """The config, as the file, the env vars and the flags have it, for a main
        function to go by:

            app.run(app.config.entrypoint)
            port = app.config.server.port

        It is the ``ConfigService`` that the container has: Kumiki's own, or the app's.
        Whatever the container fills in needs that by its type. A setting is read when
        it is asked for, and stays as it is from then on. Until then code can set it:
        ``app.config["server.port"] = 9000``. What has to be waited for is for a
        command: ``await config.resolve("token")``.
        """
        if not self._is_ready:
            self._get_ready(())
        return self._the_config()

    def _the_config(self) -> ConfigService:
        try:
            return self.container._now(ConfigService, (), None)
        except Missing as error:
            if not error.waits or _in_a_loop():
                raise
        found = self.container.get(ConfigService)
        return self._the_runner().run(found, context=copy_context())

    def _get_ready(self, flags: tuple[str, ...]) -> None:
        # Which ``--help`` doesn't need.
        from .logs.setup import set_up

        if not self._is_ready:  # the modules can log too
            set_up(self.container, section.before(self.container))
        self._load_modules()
        set_up(self.container, section.after(self.container, Arguments(flags)))
        self._is_ready = True

    def _load_modules(self) -> None:
        if self.autoload:
            self.modules.load_all()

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
        line in the log when the command was there to go on, as one that serves is, and
        plain text for whoever typed another. A bug isn't for this, and goes on with its
        traceback."""
        if not isinstance(error, KubedError):
            raise error
        if self._run.holds:
            level = level_of(error, logging.ERROR)
            log.log(level, "%s ended", self.name, exc_info=error)
        else:
            from .logs.masks import masked

            said = "\n  ".join([f"{self.name}: {error}", *more_of(error)])
            print(masked(said), file=sys.stderr)
            log.debug("%s", self.name, exc_info=error)
        wrong = isinstance(error, Invalid | SetupError)
        return Exit.INVALID if wrong else Exit.FAILED

    def _the_runner(self) -> asyncio.Runner:
        """One for the whole life of the app. So what a command has built or started is
        there for the next one, and stands still in between."""
        if self._runner is None:
            self._runner = asyncio.Runner()
            # When nothing can use it any more.
            self._drop = weakref.finalize(self, _dropped, self._runner)
        return self._runner

    def _look_after(self) -> None:
        """Something that a command started runs by now. Stopping it is for the app's
        own code, and a process that ends without that has to say so."""
        if not self._watched and any(each.running for each in self._run.beside):
            self._watched = True
            # As atexit, and before Python waits for threads, which one that is stuck in
            # what runs would keep it from. A name of Python's own, from 3.9 on.
            at_the_end = getattr(threading, "_register_atexit", atexit.register)
            thread = threading.current_thread()
            try:
                at_the_end(self._ends, thread)
            except RuntimeError:  # the main thread has ended, and Python waits for this
                threading.Thread(target=self._ends, args=(thread,)).start()

    def _ends(self, thread: threading.Thread) -> None:
        """The main thread has ended, and when the one that ran the app has too, this is
        the last moment that the exit code can be changed at. It says what was left, and
        doesn't stop it: how is for the app to know."""
        if thread is not threading.current_thread():
            thread.join()
        from .background import left_running

        error = left_running(self.name, self._run.beside)
        if error is None or self._run.going:
            return
        log.critical("%s left something running", self.name, exc_info=error)
        over = threading.Timer(_AT_THE_END, os._exit, (Exit.FAILED,))
        over.daemon = True
        over.start()
        if self._drop is not None:
            self._drop.detach()
        atexit._run_exitfuncs()  # since nothing calls them after this
        with suppress(Exception):
            sys.stdout.flush()
        os._exit(Exit.FAILED)

    async def _life(self, what: Callable[[], Awaitable[int]]) -> int:
        """Runs ``what`` until it ends, by itself or when it was told to."""
        run, errors = self._run, list[BaseException]()
        for each in run.beside:
            if each.running and each.task.get_loop() is not asyncio.get_running_loop():
                raise RuntimeError(
                    f"{each.says} goes on in another event loop, which stands still "
                    "here: run all commands by app.run, or all in one loop"
                )
        APP.set(self)
        told = asyncio.create_task(run.told_to_stop())
        running = asyncio.create_task(held(what()))
        run.runs_in(running)
        try:
            await asyncio.wait({told, running}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as cancelled:  # whoever waits for this is
            run.stop(cancelled)
        with suppress(asyncio.CancelledError):  # once more, which waits for no ending
            if not run.cancelled:
                await run.until_it_can_be_cut(running)
        told.cancel()
        ended = running.done()  # by itself
        code = Exit.OK if run.signal is None else 128 + run.signal
        if not ended and not run.cancelled:  # as by a signal that breaks into something
            run.cancelled = True
            if not running.cancelling():  # as it is when the loop ends all that it has
                running.cancel()
        while not running.done():
            try:
                await asyncio.wait([running])
            except asyncio.CancelledError:
                running.cancel()  # once more too
        if run.error is not None:
            errors.append(run.error)
        if not running.cancelled():
            error = running.exception()
            if error is None:
                code, error = running.result()
            if error is not None:
                errors.insert(0 if ended else len(errors), error)
        elif ended and not run.told:
            said = f"{self.name} was cancelled by something that it ran"
            errors.insert(0, RuntimeError(said))
        elif run.holds:  # and something around it was cancelled with it
            code = Exit.OK
        elif run.signal is None:
            code = Exit.FAILED
        errors += run.unseen()
        if not errors:
            return code
        first = _first_of(errors)
        if isinstance(first, SystemExit):
            return _left(first.code)
        raise first

    async def _running(self, words: tuple[str, ...], given: dict[str, Any]) -> int:
        box, failed = self.container, None
        line = Arguments(words)
        # A flag of a setting may stand before the command's name.
        (await box.resolve(ConfigService)).take(line)
        self._args.hand_over(line.words)
        names = list(dict.fromkeys(n.partition(" ")[0] for n in box.names(Command)))
        name = line.left.pop(0) if line.left else line.word()
        if name not in names:
            was, name = name, box.meanings.followed(Command, name)
            if name == was:
                has = ", ".join(names) or "none"
                said = without_values([name])
                from .container.forgotten import forgotten

                no = f"there is no command {said!r}" if name else "no command was given"
                said = f"{no}: it has {has}"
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
            also(error, failed)  # from what the command had for its call
        else:
            return self._exit_code(result)
        raise failed

    def _exit_code(self, result: Any) -> int:
        """An ``Exit`` is the exit code. Whatever else a command returns is printed. So
        is a number, as it would be a surprise for ``count`` to fail with 21."""
        if result is None or isinstance(result, Exit):
            return result or Exit.OK
        told = self.container.meanings.told

        def plain(value: Any) -> Any:
            if (found := told(value)) is value:
                name = type(value).__qualname__
                raise TypeError(f"a {name} can't be written as JSON")
            return found

        result = told(result)
        if not isinstance(result, str):
            from pydantic_core import to_json

            result = to_json(result, indent=2, fallback=plain).decode()
        print(result, flush=True)
        return Exit.OK


def _in_a_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _first_of(errors: list[BaseException]) -> BaseException:
    """The one that comes out. The others are logged. What was foreseen comes out of its
    group, so that ``except`` finds its kind."""
    apart = [each for error in errors for each in known(error) or [error]]
    first, *others = {id(error): error for error in apart}.values()
    for error in others:
        also(error, first)
    return first


def also(error: BaseException, first: BaseException) -> None:
    """For an error that came after ``first``, which is raised. It isn't another one
    when it only says the same. A bug is always said."""
    if not (again := _said(error)) or not again <= _said(first):
        log.error("another error, after the first", exc_info=error)


def _said(error: BaseException) -> set[str]:
    """What was foreseen and is in ``error``, or nothing when there is a bug in it."""
    if isinstance(error, BaseExceptionGroup):
        each = [_said(one) for one in error.exceptions]
        return set().union(*each) if all(each) else set()
    return {str(error)} if isinstance(error, KubedError) else set()


def _dropped(runner: asyncio.Runner) -> None:
    """For an app that is gone, or a process that ends: no task is left for Python to
    wonder about. It waits for none that doesn't listen."""
    loop = runner.get_loop()
    if not _in_a_loop():  # as one does in which an app is collected, such as a test's
        if left := asyncio.all_tasks(loop):
            for each in left:
                each.cancel()
            loop.run_until_complete(asyncio.wait(left, timeout=0.5))
        loop.run_until_complete(loop.shutdown_asyncgens())
    loop.close()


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
