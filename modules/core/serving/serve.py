"""What goes on around a ``Server``, whoever starts and stops it.

Its commands ``start``, ``stop`` and ``serve`` are its methods, and an app that has to
do something before or after writes a command of its own around them:

    @command
    async def serve(server: Server, db: Db):
        await db.warm()
        await server.serve()
        await db.flush()

``serve`` is the other two with a wait between them, until the app is told to stop. That
is being cancelled: it takes nothing new, finishes what it had begun, and returns.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import sys
from collections.abc import Awaitable, Callable
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any, ClassVar

from ..container.container import _CALL
from ..container.moments import also
from ..errors import level_of
from ..interfaces.worker import _asker
from ..leaving import held
from ..registry import registry
from ..registry.symbols import name_of
from ..run import APP, Run

if TYPE_CHECKING:
    from ..interfaces import Server

log = logging.getLogger("kubed.core")

# The server that something is a part of the serving of, such as a request. It can't
# wait for the end of that. And so that a class can call its base's ``serve``.
_WITHIN: ContextVar[Server | None] = ContextVar("kubed_core_within", default=None)
# The one whose own ``stop`` runs, so that it can call its base's.
_TELLS: ContextVar[Server | None] = ContextVar("kubed_core_tells", default=None)


@dataclass(frozen=True)
class Draining:
    """What serves was told to stop, and it still answers. Once the hooks on this have
    run it takes nothing new. So it is for what has requests wait, which they can't
    finish by themselves, and for the time that it takes until nobody sends any more."""

    last_first: ClassVar[bool] = True


def around_serve(serve: Callable[[Any], Awaitable[None]]) -> Any:
    """``serve`` of a class, with all of this around it."""

    @functools.wraps(serve)
    async def serves(self: Server) -> None:
        app = APP.get()
        if app is None or not app._run.going or _WITHIN.get() is self:
            await serve(self)
        else:
            await _until_stopped(self, app)

    serves.__kubed_around__ = True  # type: ignore[attr-defined]
    return serves


def around_stop(stop: Callable[[Any], Awaitable[None]]) -> Any:
    """``stop`` of a class, which waits for the end of what it has told to end."""

    @functools.wraps(stop)
    async def stops(self: Server) -> None:
        serving = self._serving
        # Its own ``serve`` or ``stop`` calls it, or there is no app.
        alone = APP.get() is None if serving is None else serving.is_this()
        if alone or _TELLS.get() is self:
            await stop(self)
        elif serving is not None:
            await serving.finish()

    stops.__kubed_around__ = True  # type: ignore[attr-defined]
    return stops


async def start(server: Server) -> None:
    """It answers when this returns, and an error that keeps it from that comes out.
    What goes wrong later is in the log, and comes out of ``app.run``, as a worker's
    does."""
    app = APP.get()
    if app is None or not app._run.going:
        raise RuntimeError(
            f"{called(server)} is started by what an app runs, and none runs here"
        )
    if (serving := server._serving) is not None:
        if serving.told:
            raise RuntimeError(_once(server, "is being stopped, and "))
        await serving.answers()  # somebody may be starting it
        return
    # It goes on without whoever starts it, and has nothing of theirs.
    context = Context()
    context.run(APP.set, app)
    serving = Serving(server, app, context)
    try:
        await serving.answers()
    except asyncio.CancelledError:
        if app._run.heard():
            await serving.finish()
        else:
            await serving.cut()
        raise
    except BaseException:
        await serving.cut()
        raise
    serving.goes_on()


async def _until_stopped(server: Server, app: Any) -> None:
    """Serves until the app is told to stop, and what had begun is finished. One that
    was started before is held from here on. When the server ends by itself, the app is
    told to stop.

    Then it returns, and what comes after it still runs. An error of the server comes
    out of it, and of the app too. Whoever needs something done in any case writes
    ``finally``.
    """
    run: Run = app._run
    failed, serving = None, server._serving
    if serving is None and run.cancelled:
        return
    if server._spent or (serving is not None and serving.held):
        raise RuntimeError(_once(server))
    try:
        try:
            if serving is not None:
                serving.hold()
            elif not run.told:  # before it came to this
                serving = Serving(server, app, copy_context(), held=True)
            if serving is not None:
                await serving.answers()
                await serving.ended()
        except Exception as error:  # noqa: BLE001 - it comes out below
            failed = error
            run.stop(error, "an error ended it")
        else:
            run.stop(reason="what it served has ended")
        await asyncio.Event().wait()  # until this is cancelled
    except asyncio.CancelledError:
        if not run.heard():  # somebody else's, such as a timeout around it
            if serving is not None:
                await serving.cut()
            raise
    if serving is not None:
        await serving.finish()
    if failed is not None:
        raise failed


class Serving:
    """One server from its start until it has stopped, whoever does the two."""

    def __init__(
        self, server: Server, app: Any, context: Context, *, held: bool = False
    ) -> None:
        if server._spent:
            raise RuntimeError(_once(server))
        self.server, self.name, self.held = server, called(server), held
        self.told = False  # to stop
        self.started_at = _asker()
        self.error: BaseException | None = None  # that has come out nowhere yet
        self._app, self._run = app, app._run
        self._since = monotonic()
        self._answers = False
        self._ending: asyncio.Task[None] | None = None
        self._awaited = False  # by somebody who hears how it ended
        if registry.MARKED:
            from ..container.forgotten import forgotten

            if why := forgotten(app.container.meanings):
                log.warning("%s", why)
        # Not in the command's own call, or two requests would share a transient.
        context.run(_CALL.set, None)
        context.run(_WITHIN.set, server)
        self._context = context
        self._task = self._beside(_held_serve(server))
        self._up: asyncio.Task[None] | None = None
        from ..interfaces import Server

        if type(server).answering is Server.answering:
            self._say()  # and then it begins
        else:
            self._up = self._beside(self._once_it_answers())
        server._serving = self
        app._served.append(self)

    def _beside(self, what: Any) -> asyncio.Task[Any]:
        return asyncio.create_task(what, name=self.name, context=self._context.copy())

    @property
    def running(self) -> bool:
        return not self._task.done()

    def is_this(self) -> bool:
        return asyncio.current_task() is self._task

    # -- starting ----------------------------------------------------------------------

    async def _once_it_answers(self) -> None:
        await self.server.answering()
        self._say()

    async def answers(self) -> None:
        """Returns once it does, or has ended by itself. What it failed with before that
        comes out."""
        if self._up is None:
            await asyncio.sleep(0)  # what fails at once has failed by then
        else:
            both = (self._task, self._up)
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
            if self._up.cancelled():  # who started it has given up
                await asyncio.wait([self._task])
            elif self._up.done():
                self._up.result()
        if self._task.done():
            self._raise(self._how())

    def goes_on(self) -> None:
        """Nobody waits for it from here on."""
        self._task.add_done_callback(self._by_itself, context=self._context.copy())

    def hold(self) -> None:
        """Somebody does."""
        self.held = self._run.holds = True
        self._say_who_waits()

    async def ended(self) -> None:
        await asyncio.wait([self._task])
        self._raise(self._how())

    def _how(self) -> BaseException | None:
        """What it ended with."""
        if self._task.cancelled():
            return RuntimeError(f"{self.name} was cancelled")
        return self._task.exception() or self._task.result()[1]

    def _raise(self, error: BaseException | None) -> None:
        """A ``SystemExit`` would end the loop in a task, and ends the run instead."""
        if isinstance(error, Exception):
            raise error
        if error is not None:
            self._run.stop(error)

    def _say(self) -> None:
        """That the app serves, and what (RULE-75)."""
        if (logs := sys.modules.get("kubed.core.logs.setup")) is not None:
            logs.LOGS.take_off()  # what the server's library put up while it was built
        self._answers = True
        app = " ".join(filter(None, (self._run.name, self._run.version())))
        log.info("%s serves %s", app, self.name)
        if self.held:
            self._run.holds = True
            self._say_who_waits()

    def _say_who_waits(self) -> None:
        """Not before somebody holds it, since the next command may start them."""
        from .workers import named, never_started

        its = getattr(self.server, "workers", ())
        if left := [n for n in never_started(self._app.container) if n not in its]:
            log.info("nothing has started %s", named(left))

    # -- its end -----------------------------------------------------------------------

    def _by_itself(self, _task: Any) -> None:
        if self.held or self.told:
            return  # who did that says how it ended
        error = self._how()
        if error is None:
            log.info("%s has ended by itself", self.name)
        elif isinstance(error, Exception):
            self._keep(error)
        else:
            self._run.stop(error)
        self._let_go()

    def _keep(self, error: BaseException) -> None:
        """For the run that goes on, or else the next one (RULE-142)."""
        self.error = error
        at = self.started_at[-1]
        said = "%s has ended with an error. It was started in %s (%s:%s)"
        where = (self.name, at.name, at.filename, at.lineno)
        log.log(level_of(error, logging.ERROR), said, *where, exc_info=error)

    async def cut(self) -> None:
        """Ends it, and waits until it has."""
        self.told = True
        if self._ending is not None and not self._ending.done():
            self._awaited = True
            self._ending.cancel()
            await asyncio.wait([self._ending])
        await self._cut()
        self._let_go()

    async def _cut(self) -> None:
        both = [each for each in (self._up, self._task) if each is not None]
        for each in both:
            each.cancel()
        await asyncio.wait(both)

    async def finish(self) -> None:
        """What had begun is finished, for as long as the server takes, and an error on
        the way comes out. Whoever gives up waiting, as a timeout does, cuts that off.

        From within, such as a request, this tells it and doesn't wait, since that has
        to be finished too."""
        if self._ending is None:
            self.told = True
            self._ending = self._beside(self._finish())
            self._ending.add_done_callback(self._has_finished)
        if _WITHIN.get() is self.server:
            return
        self._awaited = True
        run, was = self._run, self._run.cancelled
        while not self._ending.done():
            try:
                await asyncio.wait([self._ending])
            except asyncio.CancelledError:
                if not was and run.heard():  # it is told what it does already
                    was = True
                    continue
                await self.cut()
                raise
        if not self._ending.cancelled():
            self._ending.result()

    def _has_finished(self, ending: asyncio.Task[None]) -> None:
        if ending.cancelled() or (error := ending.exception()) is None:
            return
        if not self._awaited:
            self._keep(error)
            self._app._served.append(self)

    async def _finish(self) -> None:
        errors: list[BaseException] = []
        task, run, told = self._task, self._run, monotonic()
        if self._answers:
            log.info("stopping %s: %s", self.name, run.reason)
        try:
            if self._answers:
                try:
                    await self._app.container.tell(Draining())
                except BaseExceptionGroup as error:  # it ends all the same
                    errors.append(error)
            if not task.done():
                _TELLS.set(self.server)
                try:
                    await self.server.stop()
                except Exception as error:  # noqa: BLE001 - it ends all the same
                    errors.append(error)
                    task.cancel()  # it doesn't know that it has to end
            await asyncio.wait([task])
        except asyncio.CancelledError:
            await self._cut()
            for each in errors:
                also(each)
            raise
        finally:
            if self._up is not None:
                self._up.cancel()
            self._let_go()
        if not task.cancelled():
            error = self._how()
            if not isinstance(error, Exception):
                self._raise(error)
            elif error is not run.error:
                errors.append(error)
        if self._answers:
            log.info(
                "stopped %s, after %.1f s. It had served for %s",
                *(self.name, monotonic() - told),
                timedelta(seconds=round(told - self._since)),
            )
        elif run.error is None:
            log.info("%s ended before it answered: %s", self.name, run.reason)
        if errors:
            raise BaseExceptionGroup("serving", errors) if errors[1:] else errors[0]

    def _let_go(self) -> None:
        """It has served. Who asks for one the next time gets a new one, unless somebody
        else than the container made it."""
        if self.server._serving is self:
            self.server._serving = None
            self.server._spent = self._app.container.forget(self.server)
        if self.error is None and self in self._app._served:
            self._app._served.remove(self)


async def _held_serve(server: Server) -> Any:
    return await held(server.serve())


def called(server: Server) -> str:
    return getattr(server, "says", None) or name_of(type(server))


def _once(server: Server, why: str = "") -> str:
    return (
        f"{called(server)} {why}serves once. The commands start and serve have a new "
        "one each time, and so has what asks for one when it is called"
    )


def unseen(app: Any) -> list[BaseException]:
    """What servers have ended with and has come out nowhere but in the log, once."""
    ended = [each for each in app._served if each.error is not None]
    for each in ended:
        app._served.remove(each)
    return [each.error for each in ended]
