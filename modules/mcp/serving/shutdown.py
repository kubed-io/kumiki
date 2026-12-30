"""Open ``subscriptions/listen`` streams end cleanly when an HTTP server stops.

A listen stream lasts until its client disconnects. When uvicorn stops, it closes its
listeners and waits ``timeout_graceful_shutdown`` for the open requests to finish, and
a listen never does: uvicorn cancels it at the timeout and logs an ERROR, and the SDK's
handler logs a traceback for it. ``run()`` puts two pieces in its way, on HTTP only.

``kubed.server``'s ``stop_hook()`` records the stop the moment the signal lands, before
uvicorn starts its wait.

``_EndListens`` is a pure ASGI middleware. Once a listen's body is read, it gives the
SDK an ``http.disconnect`` when the stop comes, which ends the stream's handler as a
client leaving would. Then it closes the response with an empty final body, so the
client reads the end of the stream. Every other request is passed straight to the app
and keeps the graceful timeout to finish; one still running past it is cancelled, and
uvicorn logs it, as before.
"""

from __future__ import annotations

import asyncio
import logging

from starlette.middleware import Middleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kubed.server.stop import Stop as _Stop
from kubed.server.stop import stop_hook as _stop_hook  # noqa: F401  (app's)

log = logging.getLogger("kubed.mcp._shutdown")

_LISTEN = b"subscriptions/listen"
_DISCONNECT: Message = {"type": "http.disconnect"}
_END: Message = {"type": "http.response.body", "body": b"", "more_body": False}


def _is_listen(scope: Scope) -> bool:
    """A POST naming ``subscriptions/listen`` in its ``Mcp-Method`` header.

    The SDK refuses a request whose header and body name different methods, so the
    header alone says what the request is.
    """
    if scope["type"] != "http" or scope.get("method") != "POST":
        return False
    return any(
        name == b"mcp-method" and value == _LISTEN
        for name, value in scope.get("headers", ())
    )


class _EndListens:
    """Ends a ``subscriptions/listen`` stream cleanly when the server begins to stop."""

    def __init__(self, app: ASGIApp, stop: _Stop) -> None:
        self.app = app
        self.stop = stop

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _is_listen(scope):
            await self.app(scope, receive, send)
            return
        stop = self.stop.event()
        body_read = False
        stopped = False
        started = False
        complete = False

        async def receive_until_stop() -> Message:
            nonlocal body_read, stopped
            if not body_read:
                message = await receive()
                if message["type"] == "http.request" and not message.get("more_body"):
                    body_read = True
                return message
            if stopped or stop.is_set():
                stopped = True
                return dict(_DISCONNECT)
            received = asyncio.ensure_future(receive())
            stopping = asyncio.ensure_future(stop.wait())
            try:
                await asyncio.wait(
                    (received, stopping), return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                received.cancel()
                stopping.cancel()
            if received.done() and not received.cancelled():
                return received.result()
            stopped = True
            return dict(_DISCONNECT)

        async def tracked(message: Message) -> None:
            nonlocal started, complete
            if message["type"] == "http.response.start":
                started = True
            elif message["type"] == "http.response.body" and not message.get(
                "more_body"
            ):
                complete = True
            await send(message)

        await self.app(scope, receive_until_stop, tracked)
        if not stopped or complete:
            return
        if not started:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/event-stream")],
                }
            )
        await send(dict(_END))
        log.debug("listen stream ended: the server is stopping")


def _listen_ender(stop: _Stop) -> Middleware:
    """``_EndListens`` as Starlette middleware, ending listens on ``stop``."""
    return Middleware(_EndListens, stop=stop)
