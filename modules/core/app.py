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
from collections.abc import Callable, Sequence
from contextlib import suppress
from contextvars import copy_context
from enum import IntEnum
from importlib import import_module, metadata
from typing import TYPE_CHECKING, Any, TypeVar

from . import principal, serving  # noqa: F401 - what the core brings is there
from .container.container import Container
from .container.moments import also
from .container.plain import package_of
from .errors import (
    Invalid,
    KubedError,
    Misconfigured,
    Missing,
    SetupError,
    known,
    level_of,
    more_of,
)
from .interfaces import Server, Worker
from .leaving import held
from .logs import section  # noqa: F401 - the core's own setting
from .modules import Modules
from .registry import registry
from .registry.given import AppArguments
from .registry.inputs import Arguments, without_values
from .registry.module import KubedModule
from .registry.running import (
    Command,
    CommandEnded,
    CommandStarting,
    implied,
)
from .run import APP, Run
from .settings.fields import is_setting_class
from .settings.held import Setting, hidden_in, value_of
from .settings.walk import as_json, told
from .usage import usage

M = TypeVar("M", bound=KubedModule)

if TYPE_CHECKING:
    from .serving.config import AppConfig, ConfigService
    from .serving.serve import Serving

__all__ = [
    "App",
    "CommandEnded",
    "CommandStarting",
    "Exit",
]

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
        self.container.provide(AppArguments, self._args)
        self.autoload = autoload
        self._version = version
        self.container.restrict(Command, implies=implied)
        self.container.restrict(Worker)
        self.container.restrict(Server)
        self._run = Run(name, self._known_version)
        self.container.provide(Run, self._run)
        self._served: list[Serving] = []  # what serves, or failed and wasn't told yet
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

    def run(self, *words: str, **given: Any) -> int:
        """Runs one command until it ends or is told to stop, and gives the exit code.

        ``words`` are the command's name and its arguments, as a person types them:
        ``app.run(*sys.argv[1:])``. What the container has of type ``Command`` with that
        name is called: the app's, one of a module that is loaded, or the core's. What
        is ``given`` goes before the command line, an env var and a default. A flag of a
        setting counts from the app's own ``args`` too, after those in ``words``.

        With ``--help`` anywhere in it, nothing is run, and what the words lead to is
        explained. When the app was started with it, and it isn't in ``words``, what the
        app can be started with is. ``--version`` in place of a command prints the app's
        version alone.
        """
        if words[:1] == ("--version",):
            print(self.name, self.version)
            return Exit.OK
        flags = words[: words.index("--")] if "--" in words else words
        if "--help" in flags:
            self._load_modules()
            left = [each for each in flags if each != "--help"]
            return self._until_stopped(lambda: self._helping(left))
        if self._args.help and self._explains(words):
            return Exit.OK
        self._get_ready(flags)
        return self._until_stopped(lambda: self._running(words, given))

    def _explains(self, words: Sequence[str]) -> bool:
        """Says once what the app can be started with, when somebody asks for that. With
        a word that no setting takes, they ask about a command, and the main function
        has to hand the line to it."""
        from .usage import usage_of_the_app

        self._load_modules()
        settings = self.container.meanings.settings
        settings.given()
        if self._args.more_than(max(settings.there().words, default=0)):
            return False
        if not self._explained:
            self._explained = True
            print(usage_of_the_app(self.container, self.name, words))
        return True

    @property
    def config(self) -> AppConfig:
        """The config, as the file, the env vars and the flags have it, for a main
        function to go by:

            app.run(app.config.entrypoint)
            port = app.config.server.port

        A setting is read when it is asked for, and stays as it is from then on. Until
        then code can set it: ``app.config["server.port"] = 9000``. Whatever the
        container fills in needs the ``ConfigService`` for the same.
        """
        from .serving.config import AppConfig

        if not self._is_ready:
            self._get_ready(())
        return AppConfig(self)

    def _configured(self, path: str) -> Any:
        self.container.meanings.settings.given()  # or a wrong line is a setting's fault
        config = self._the_config()
        if _in_a_loop():  # within a command, which can't wait for what isn't async
            return config.get_now(path)
        try:
            return self._the_runner().run(config.get(path), context=copy_context())
        except (Invalid, Misconfigured):
            # Whoever asks how the app is started doesn't know yet what it needs.
            if self._args.help and self._explains(()):
                raise SystemExit(Exit.OK) from None
            raise

    def _the_config(self) -> ConfigService:
        from .serving.config import ConfigService

        if _in_a_loop():
            return self.container._now(ConfigService, (), None)
        found = self.container.get(ConfigService)
        return self._the_runner().run(found, context=copy_context())

    def _get_ready(self, flags: tuple[str, ...]) -> None:
        from .logs.setup import set_up, set_up_again  # which ``--help`` doesn't need

        set_up(self.container, flags)
        self._load_modules()
        set_up_again(self.container, flags)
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

    def _check_no_loop(self) -> None:
        if _in_a_loop():
            raise RuntimeError(
                f"{self.name} has an event loop of its own, so app.run can't be called "
                "where one runs already"
            )

    def _the_runner(self) -> asyncio.Runner:
        """One for the whole life of the app. So what a command has built or started is
        there for the next one, and stands still in between."""
        if self._runner is None:
            self._runner = asyncio.Runner()
            # When nothing can use it any more.
            self._drop = weakref.finalize(self, _dropped, self._runner)
        return self._runner

    def _look_after(self) -> None:
        """A worker or a server runs by now. Stopping it is for the app's own code, and
        a process that ends without that has to say so."""
        from .serving.left import is_running

        if not self._watched and is_running(self):
            self._watched = True
            # As atexit, and before Python waits for threads, which one that is stuck in
            # a worker's round would keep it from. A name of Python's own, from 3.9 on.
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
        from .serving.left import left_running

        error = left_running(self)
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

    def _until_stopped(self, what: Callable[[], Any]) -> int:
        run = self._run
        if run.going:
            raise RuntimeError(f"{self.name} is running already")
        self._check_no_loop()
        runner = self._the_runner()
        try:
            with run.one():
                return runner.run(self._life(run, what), context=copy_context())
        finally:
            self.container.values.pop(Arguments, None)  # the line was for this command
            self._look_after()

    async def _life(self, run: Run, what: Any) -> int:
        """Runs ``what`` until it ends, by itself or when it was told to."""
        from .serving import serve, workers

        errors: list[BaseException] = []
        APP.set(self)
        told = asyncio.create_task(run.told_to_stop())
        running = asyncio.create_task(held(what()))
        try:
            await asyncio.wait({told, running}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as cancelled:  # the loop itself is ending
            run.stop(cancelled)
        told.cancel()
        ended = running.done()  # by itself
        code = Exit.OK if run.signal is None else 128 + run.signal
        if not ended:
            if not run.cancelled:  # as a signal does that breaks into something
                run.cancelled = True
                running.cancel()
            await asyncio.wait([running])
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
        errors += workers.unseen(self.container) + serve.unseen(self)
        if not errors:
            return code
        first = _first_of(errors)
        if isinstance(first, SystemExit):
            return _left(first.code)
        raise first

    async def _running(self, words: tuple[str, ...], given: dict[str, Any]) -> int:
        box, failed = self.container, None
        line = Arguments(words)
        box.meanings.settings.take(line)  # they may stand before the command's name
        box.meanings.settings.hand_over(line)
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
            also(error)  # from what the command had for its call
        else:
            return _exit_code(result)
        finally:
            box.warn_of_the_file()
        raise failed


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
        also(error)
    return first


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


def _exit_code(result: Any) -> int:
    """An ``Exit`` is the exit code. Whatever else a command returns is printed. So is
    a number, as it would be a surprise for ``count`` to fail with 21."""
    if result is None or isinstance(result, Exit):
        return result or Exit.OK
    if isinstance(result, Setting) or is_setting_class(type(result)):
        result = told(value_of(result), hidden_in(result))
    if not isinstance(result, str):
        from pydantic_core import to_json

        result = to_json(result, indent=2, fallback=as_json).decode()
    print(result, flush=True)
    return Exit.OK
