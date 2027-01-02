"""The ``Server`` of ``kubed-server``, on uvicorn."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from collections.abc import Awaitable, Callable, Iterator
from time import monotonic
from typing import TYPE_CHECKING, Any

import uvicorn
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from kubed.core import Hooks, Run, SetupError
from kubed.core.errors import level_of
from kubed.core.principal import WHO
from kubed.server import Server
from kubed.server.task import answers, ended

from ..auth.sign_in import SignIn
from ..endpoints.app import put_together
from ..endpoints.probes import give_way, is_probe, others
from ..problems.edge import Problems, asked
from ..problems.problem import problem
from .door import door, let_pages_in
from .foreign import is_local

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kubed.core import Container

    from .settings import HttpSettings

log = logging.getLogger("kubed.http")
requests = logging.getLogger("kubed.http.requests")

_BACKLOG = 2048  # uvicorn's own


async def made(
    container: Container, settings: HttpSettings, run: Run, *, for_probes: bool = False
) -> HttpServer | None:
    """The server of an app, or None when nobody put anything in it. The probes alone
    are enough only ``for_probes``. It takes its port when it starts, and not here: who
    needs it to stop it makes one too, when there is none."""
    about: dict[str, Any] = {"title": run.name, "version": run.version() or "unknown"}
    if not settings.openapi:
        about["openapi_url"] = None
    await container.get(SignIn)  # what is wrong with it is said before anything else
    http = put_together(container, **about)
    had = _served_by(http.app)
    await (await container.get(Hooks)).run("http:assembling", http)
    if not (for_probes or others(container) or _served_by(http.app) != had):
        return None
    give_way(http.app)
    # Once more, around the middlewares that came: one that refuses somebody does it by
    # an error too. The first one is inside of them, so that they see its answers.
    http.app.add_middleware(Problems, statuses=http.statuses)
    let_pages_in(http.app, settings)

    async def listen() -> list[socket.socket]:
        sockets = await _listening(settings.host, settings.port)
        local = all(is_local(each.getsockname()[0]) for each in sockets)
        try:
            its = Middleware(await door(container, http, local))
        except BaseException:
            for each in sockets:
                each.close()
            raise
        # The innermost of them: a hook can have put some there too.
        http.app.user_middleware.append(its)
        return sockets

    return HttpServer(http.app, listen, settings.graceful_timeout)


def _served_by(app: FastAPI) -> int:
    """How many routes it has. FastAPI keeps those of ``app.frontend`` by themselves."""
    return len(app.routes) + len(getattr(app.router, "_low_priority_routes", ()))


async def _listening(host: str, port: int) -> list[socket.socket]:
    """The sockets of an address, as asyncio takes them. Here and not in uvicorn, which
    would leave with a code of its own after the app said that it has started."""
    loop = asyncio.get_running_loop()
    try:
        taken = await loop.create_server(
            asyncio.Protocol, host, port, start_serving=False
        )
    except (OSError, OverflowError) as error:  # the latter for a port above 65535
        raise SetupError(f"can't listen on {host}:{port}") from error
    sockets = [each.dup() for each in taken.sockets]
    taken.close()
    try:
        for each in sockets:  # on Linux, two can have one port until one listens
            each.listen(_BACKLOG)
    except OSError as error:
        for each in sockets:
            each.close()
        raise SetupError(f"can't listen on {host}:{port}") from error
    return sockets


class HttpServer(Server):
    def __init__(
        self,
        app: ASGIApp,
        listen: Callable[[], Awaitable[list[socket.socket]]],
        graceful: float,
    ) -> None:
        self.listen, self.graceful = listen, graceful
        self.up = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        logging.getLogger("uvicorn.error").addFilter(_unsaid)
        self.edge = _Edge(app)
        self.uvicorn = _Uvicorn(
            uvicorn.Config(self.edge, lifespan="on", log_config=None, access_log=False)
        )
        self.uvicorn.http = self

    async def start(self) -> None:
        """Returns once it takes connections, so after the lifespan of the app has
        begun."""
        sockets = await self.listen()
        self._task = asyncio.create_task(self._serve(sockets), name="uvicorn")
        await answers(self._task, self.up)

    async def stop(self) -> None:
        """Takes nothing new. What has begun has ``server.graceful_timeout``, and then
        uvicorn cuts it off."""
        if self._task is not None:
            within: Any = self.graceful
            self.uvicorn.config.timeout_graceful_shutdown = within
            self.uvicorn.should_exit = True
            await self._task

    async def ended(self) -> None:
        if self._task is not None:
            await ended(self._task)

    async def _serve(self, sockets: list[socket.socket]) -> None:
        try:
            await self.uvicorn.serve(sockets)
        except SystemExit as leaving:  # the app's lifespan didn't start
            raise self.edge.failed or RuntimeError("uvicorn has left") from leaving
        except asyncio.CancelledError:
            self._cut()
            raise
        finally:  # what was cut ends before it says that it has
            if left := self._left():
                await asyncio.wait(left, timeout=1)
            for each in sockets:
                each.close()
        if self.edge.failed is not None:
            raise self.edge.failed

    def _left(self) -> list[asyncio.Task[Any]]:
        """What uvicorn has begun and has not ended."""
        tasks = (*self.uvicorn.server_state.tasks, self.edge.life)
        return [each for each in tasks if each is not None and not each.done()]

    def _cut(self) -> None:
        for each in getattr(self.uvicorn, "servers", ()):  # when it got that far
            each.close()
        for task in self._left():
            task.cancel()


class _Uvicorn(uvicorn.Server):
    http: HttpServer

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        """They are the core's (RULE-47)."""
        yield

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        for each in sockets or ():
            host, port = each.getsockname()[:2]
            host = f"[{host}]" if ":" in host else host
            log.info("listening on http://%s:%d", host, port)
        self.http.up.set()


class _Said(Exception):
    """An answer has failed, and that is in the log. Uvicorn has to hear of it, to cut
    the connection when the answer had begun."""


def _unsaid(record: logging.LogRecord) -> bool:
    """A filter for uvicorn's logger, which would say it again."""
    return not (record.exc_info and isinstance(record.exc_info[1], _Said))


class _Edge:
    """Around the whole app: the line for each request, and for what failed and nothing
    inside has dealt with."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.failed: Exception | None = None  # what its lifespan raised
        self.life: asyncio.Task[Any] | None = None  # uvicorn's, which it leaves behind

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        at, status = monotonic(), 0

        async def sending(message: Message) -> None:
            nonlocal status
            if message["type"] == "websocket.accept":
                status = 101
            elif message["type"] == "websocket.close" and not status:
                status = 403
            status = message.get("status", status)
            await send(message)

        try:
            await self.app(scope, receive, sending)
        except (ClientDisconnect, WebSocketDisconnect):
            pass  # nobody is there to be answered
        except asyncio.CancelledError:  # it took longer than ``graceful``
            log.error("%s was cut off: the app had to stop", asked(scope))
            if status or scope["type"] != "http":
                raise _Said from None
            await problem(503)(scope, receive, sending)
        except Exception as error:
            level = level_of(error, logging.ERROR)
            log.log(level, "%s failed", asked(scope), exc_info=error)
            raise _Said from None  # or a secret in it is masked here, and hides it
        finally:
            level = logging.DEBUG if is_probe(scope.get("endpoint")) else logging.INFO
            if requests.isEnabledFor(level):
                took = round(monotonic() - at, 3)
                client = (scope.get("client") or ("-",))[0]
                more: dict[str, Any] = {"seconds": took, "client": client}
                if (who := scope.get(WHO)) is not None:  # when it is checked
                    more["who"] = who.subject
                requests.log(level, "%s %s", asked(scope), status or "-", extra=more)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Keeps the error for ``_serve``: uvicorn would log it, and say nothing."""

        async def sending(message: Message) -> None:
            message.pop("message", None)  # its traceback, as a text
            await send(message)

        self.life = asyncio.current_task()
        try:
            await self.app(scope, receive, sending)
        except Exception as error:
            self.failed = error
            raise
        except asyncio.CancelledError:
            pass  # it was cut off, and uvicorn would log that as a failure
