"""What goes on around ``Server.serve``, whoever calls it.

The command ``serve`` is that method, and an app that has to do something before or
after writes a command of its own around it:

    @command
    async def serve(server: Server, db: Db):
        await db.warm()
        await server.serve()
        await db.flush()

Being told to stop is being cancelled: it takes nothing new, finishes what it had begun,
and returns.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import sys
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any, ClassVar

from ..container.container import _CALL
from ..container.moments import also
from ..leaving import held
from ..registry import registry
from ..registry.symbols import name_of
from ..run import APP, Run

if TYPE_CHECKING:
    from ..interfaces import Server

log = logging.getLogger("kubed.core")

# The server whose ``serve`` runs, so that a class can call its base's.
_WITHIN: ContextVar[Server | None] = ContextVar("kubed_core_within", default=None)


@dataclass(frozen=True)
class Draining:
    """What serves was told to stop, and it still answers. Once the hooks on this have
    run it takes nothing new. So it is for what has requests wait, which they can't
    finish by themselves, and for the time that it takes until nobody sends any more."""

    last_first: ClassVar[bool] = True


def around(serve: Callable[[Any], Awaitable[None]]) -> Any:
    """``serve`` of a class, with all of this around it."""

    @functools.wraps(serve)
    async def serves(self: Server) -> None:
        app = APP.get()
        if app is None or not app._run.going or _WITHIN.get() is self:
            await serve(self)
        else:
            await _Serving(self, serve, app).until_stopped()

    serves.__kubed_around__ = True  # type: ignore[attr-defined]
    return serves


class _Serving:
    """One server while it serves."""

    def __init__(self, server: Server, serve: Any, app: Any) -> None:
        self._server, self._serve, self._app = server, serve, app
        self._run: Run = app._run
        self._name = getattr(server, "says", None) or name_of(type(server))
        self._answering: asyncio.Task[Any] | None = None
        self._since = 0.0  # when it began

    async def until_stopped(self) -> None:
        """Serves until the app is told to stop, and what had begun is finished. When
        the server ends by itself, the app is told to stop.

        Then it returns, and what comes after it still runs. An error of the server
        comes out of it, and of the app too. Whoever needs something done in any case
        writes ``finally``.
        """
        run, failed, served = self._run, None, self._app._served
        if run.cancelled:
            return
        if any(each is self._server for each in served):
            raise RuntimeError(
                f"{self._name} serves once. The command serve has a new one each time, "
                "and so has what asks for one when it is called"
            )
        served.append(self._server)
        run.holds = True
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
                self._let_go()
                raise
        try:
            await self._finish()
        finally:
            self._let_go()
        if failed is not None:
            raise failed

    async def _go(self) -> None:
        if self._run.told:  # before it came to this
            return
        if registry.MARKED:
            from ..container.forgotten import forgotten

            if why := forgotten(self._app.container.meanings):
                log.warning("%s", why)
        # Not in the command's own call, or two requests would share a transient.
        context = copy_context()
        context.run(_CALL.set, None)
        context.run(_WITHIN.set, self._server)
        doing = held(self._serve(self._server))
        self._answering = asyncio.create_task(doing, name=self._name, context=context)
        self._say()
        await asyncio.wait([self._answering])
        if self._answering.cancelled():
            raise RuntimeError(f"{self._name} was cancelled")
        if (leaving := self._answering.result()[1]) is not None:
            self._run.stop(leaving)  # a SystemExit, which would end the loop here

    def _say(self) -> None:
        """That the app serves, and what (RULE-75)."""
        if (logs := sys.modules.get("kubed.core.logs.setup")) is not None:
            logs.LOGS.take_off()  # what the server's library put up while it was built
        self._since = monotonic()
        app = " ".join(filter(None, (self._run.name, self._run.version())))
        log.info("%s serves %s", app, self._name)
        from .workers import named, never_started

        its = getattr(self._server, "workers", ())
        if left := [n for n in never_started(self._app.container) if n not in its]:
            log.info("nothing has started %s", named(left))

    async def _cut(self) -> None:
        """Ends it, and waits until it has."""
        if self._answering is not None:
            self._answering.cancel()
            await asyncio.wait([self._answering])

    async def _finish(self) -> None:
        """What had begun is finished, for as long as the server takes. Whoever is
        around it and gives up waiting, as a timeout does, cuts that off."""
        if (answering := self._answering) is None:
            return
        errors: list[BaseException] = []
        run, told = self._run, monotonic()
        log.info("stopping %s: %s", self._name, run.reason)
        try:
            try:
                await self._app.container.tell(Draining())
            except BaseExceptionGroup as error:  # it ends all the same
                errors.append(error)
            if not answering.done():
                try:
                    await self._server.stop()
                except Exception as error:  # noqa: BLE001 - it ends all the same
                    errors.append(error)
                    answering.cancel()  # it doesn't know that it has to end
            await asyncio.wait([answering])
        except asyncio.CancelledError:
            await self._cut()
            for each in errors:
                also(each)
            raise
        if answering.done() and not answering.cancelled():
            error = answering.exception() or answering.result()[1]
            if isinstance(error, Exception) and error is not run.error:
                errors.append(error)
        log.info(
            "stopped %s, after %.1f s. It had served for %s",
            *(self._name, monotonic() - told),
            timedelta(seconds=round(told - self._since)),
        )
        if errors:
            raise BaseExceptionGroup("serving", errors) if errors[1:] else errors[0]

    def _let_go(self) -> None:
        """It has served. Who asks for one the next time gets a new one."""
        if not self._app.container.forget(self._server):  # somebody else made it
            self._app._served.remove(self._server)
