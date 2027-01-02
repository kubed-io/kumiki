"""``ServerModule``: the commands that start and stop an app's ``Server``, and what goes
on around that.

Every command of an app loads this, so nothing here imports more than the core.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, NamedTuple

from kubed.core import (
    Background,
    Container,
    Hooks,
    KubedModule,
    Run,
    command,
    name_of,
)
from kubed.core.leaving import held
from kubed.core.run import of_the_app

from .interface import Server

if TYPE_CHECKING:
    from kubed.core.serving.says import Says

log = logging.getLogger("kubed.server")


class Started(NamedTuple):
    server: Server
    life: Background  # until it has ended by itself
    says: Says


class ServerModule(KubedModule):
    """Brings the commands ``start``, ``stop`` and ``serve``. Each has the app's
    ``Server`` injected, whatever that is. A command of the app's own gets one of them
    as it gets anything, or needs this and calls the method:

        @command
        async def serve(module: ServerModule, server: Server, db: Db):
            await db.warm()
            await module.serve(server)
            await db.flush()
    """

    def __init__(self, container: Container) -> None:
        super().__init__(container)
        self._started: dict[int, Started] = {}  # by the id of the server, which it has

    def on_load(self) -> None:
        self.container.restrict(Server)

    @command
    async def start(self, server: Server) -> None:
        """Answers from then on, and returns.

        What was started goes on after the command that did it, until ``stop``. One
        that is started is left as it is."""
        if id(server) in self._started:
            return
        from kubed.core.serving.says import Says

        run, name = await self.container.get(Run), name_of(type(server))
        # It goes on without whoever starts it, and has nothing of theirs.
        start = held(server.start())
        starting = asyncio.create_task(start, name=name, context=of_the_app())
        try:
            _, leaving = await starting
        except asyncio.CancelledError:
            log.info("%s ended before it answered: %s", name, run.reason)
            if not starting.cancelled() and starting.exception() is None:
                await server.stop()  # it had just begun
            raise
        if leaving is not None:
            raise leaving
        life = Background(
            server.ended,
            "server",
            name,
            says=name,
            stop='`app.run("stop")` in its main function, or '
            "`await module.stop(server)`, with `module: ServerModule`",
            ended=partial(self._ended, server),
            past="kubed.server",
        )
        self._started[id(server)] = Started(server, life, Says(run, name))
        self._started[id(server)].says.serves()

    @command
    async def stop(self, server: Server) -> None:
        """Takes nothing new, and returns when what had begun is finished.

        One that isn't started is left as it is."""
        if (one := self._started.get(id(server))) is None:
            return
        if one.life.told:  # by somebody else, for whom it ends
            await asyncio.wait([one.life.task])
            return
        one.life.told = one.life.awaited = True
        await (await self.container.get(Run)).finish(self._stop(one))

    @command
    async def serve(self, server: Server) -> None:
        """Answers until it is told to stop.

        Or until it has nobody left to answer. It returns when what it had begun is
        finished."""
        from kubed.core.serving.says import say_unused

        run = await self.container.get(Run)

        async def serving() -> None:
            await self.start(server)
            run.holds = True
            say_unused(self.container)
            await self._started[id(server)].life.over()

        try:
            await run.hold(serving)
        finally:
            await self.stop(server)

    async def _stop(self, one: Started) -> None:
        """First it looks for the hooks ``server:draining``, while the server still
        answers. They are for what has requests wait, which those can't finish by
        themselves, and for the time until nobody sends any more. So they run side by
        side, and the server is stopped when each has ended, well or not."""
        one.says.stopping()
        try:
            if one.life.running:
                try:
                    await (await self.container.get(Hooks)).all(
                        "server:draining", one.server
                    )
                finally:
                    await one.server.stop()
        finally:
            await one.life.cut()
            self._let_go(one.server)
        one.life.show()
        one.says.stopped()

    def _ended(self, server: Server, error: BaseException | None) -> None:
        life = self._started[id(server)].life
        if life.awaited:  # who waits for it says how it ended
            return
        if error is None:
            log.info("%s has ended by itself", life.says)
        self._let_go(server)

    def _let_go(self, server: Server) -> None:
        """It has served. Who asks for one the next time gets a new one, unless somebody
        else than the container made it."""
        del self._started[id(server)]
        self.container.forget(server)
