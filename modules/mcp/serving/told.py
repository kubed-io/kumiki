"""``Told``: the clients hear that the plugins have changed."""

from __future__ import annotations

import asyncio
import logging
import weakref
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from fastmcp.server.middleware import Middleware

if TYPE_CHECKING:
    from fastmcp import FastMCP

log = logging.getLogger("kubed.mcp")


class Told(Middleware):
    """Tells every client that can be reached, once for each change.

    Since the protocol of 2026-07-28 a client listens for it on a stream of its own. One
    from before that is told on its connection, which is kept here from its handshake.
    Over HTTP, where the server keeps no sessions, such a client has none to be told on.
    """

    def __init__(self, server: FastMCP) -> None:
        self._server = weakref.ref(server)  # which holds this
        self._loop = asyncio.get_running_loop()
        self._shaken: weakref.WeakSet[Any] = weakref.WeakSet()
        self._telling: asyncio.Task[None] | None = None
        self._again = False

    async def on_initialize(self, context: Any, call_next: Any) -> Any:
        answer = await call_next(context)
        # The SDK makes a session for each request, and has the connection in a private
        # name. Without it such a client isn't told, as it wouldn't be over HTTP.
        session = getattr(context.fastmcp_context, "session", None)
        if (connection := getattr(session, "_connection", None)) is not None:
            self._shaken.add(connection)
        return answer

    def changed(self) -> None:
        """From any thread, as plugins are served from any."""
        with suppress(RuntimeError):  # the loop is over, and with it every client
            self._loop.call_soon_threadsafe(self._tell_soon)

    def _tell_soon(self) -> None:
        if self._telling is not None and not self._telling.done():
            self._again = True
            return
        self._telling = self._loop.create_task(self._tell())

    async def _tell(self) -> None:
        self._again = True
        while self._again:
            self._again = False
            if (server := self._server()) is None:
                return
            tell = [server.notify_resources_changed, server.notify_prompts_changed]
            for each in list(self._shaken):
                tell += [each.send_resource_list_changed, each.send_prompt_list_changed]
            for one in tell:
                try:
                    await one()
                except Exception:  # it may have gone, and the next hasn't
                    log.debug("a client wasn't told of new plugins", exc_info=True)
