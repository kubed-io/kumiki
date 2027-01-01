"""``Edge``: around each request that a server of FastMCP gets."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

import anyio
from fastmcp.exceptions import DisabledError, FastMCPError, NotFoundError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import ValidationError

from kubed.core.errors import Miswired, level_of
from kubed.core.principal import WHO, acting_as
from mcp.shared.exceptions import MCPError

from ..tools.records import McpPrompt, McpTool
from .failed import Failed, answered, log

if TYPE_CHECKING:
    from kubed.core import Container

# The key of a tool's ``_meta`` that has the kind of the error.
META = "io.kubed/error"

# How long what a cancelled request used has to close, in seconds.
_TO_CLOSE = 5
_NOT_CLOSED = "%s: closing what it used %s"

# The request that is being answered. One tool can call another, and that is no request.
_ANSWERING: ContextVar[Any] = ContextVar("kubed_mcp_answering", default=None)

# What FastMCP and the SDK have an answer for.
_THEIRS = (FastMCPError, MCPError, NotFoundError, DisabledError, ValidationError)

_NAMED: dict[str | None, tuple[str, type]] = {
    "tools/call": ("tool", McpTool),
    "prompts/get": ("prompt", McpPrompt),
}


class Edge(Middleware):
    """Makes one request one call of the container, and gives an error the form that the
    protocol has for it: a result for a tool, which a model reads, and an error for
    everything else."""

    def __init__(self, container: Container) -> None:
        self.container = container

    async def on_request(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        its = context.fastmcp_context
        request = its.request_context if its else None
        if request is None or request is _ANSWERING.get():  # somebody calls it in code
            return await self._in_call(context, call_next, join=True)
        # What is open can be that of the HTTP request which brought this one. Anything
        # else that is open is around the client, and not around this request.
        join = request.request is not None
        # By the request, and not by what goes with this task: that can have begun with
        # another one.
        who = request.request.scope.get(WHO) if join else None
        token = _ANSWERING.set(request)
        try:
            if join and who is None:
                with answered(self._asked(context)):
                    await self._check_that_it_is_open()
            with acting_as(who) if who is not None else nullcontext():
                return await self._in_call(context, call_next, join=join)
        except Failed as error:
            if context.method != "tools/call" or error.protocol:
                raise MCPError(error.number, str(error), error.data) from None
            meta = {META: error.data} if error.data else None
            return ToolResult(str(error), is_error=True, meta=meta)
        finally:
            _ANSWERING.reset(token)

    async def _check_that_it_is_open(self) -> None:
        """An error when the app has a sign-in, and what serves this over HTTP hasn't
        asked it. That is a server of somebody's own."""
        from kubed.http.auth import SignIn

        box = self.container
        if box.knows(SignIn) and await box.get(SignIn) is not None:
            raise Miswired(
                "the app checks who asks, and this MCP server doesn't: serve it with "
                "the app, or say with auth.enabled = false that it is checked elsewhere"
            )

    async def _in_call(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any], join: bool
    ) -> Any:
        """The answer, also when closing what it used failed. That comes after it, and
        is nothing that whoever asked has done."""
        answer: Any = None
        failed: Exception | None = None
        first: Exception | None = None  # as it was raised, for what is open
        try:
            async with self._call(context, join):
                try:
                    answer = await call_next(context)
                except Exception as error:  # noqa: BLE001 - it goes on below
                    failed = error
                if failed is not None:
                    first = _first(failed)
                    raise first
        except Exception as error:  # noqa: BLE001
            if error is not first:
                level, asked = level_of(error, logging.ERROR), self._asked(context)
                log.log(level, _NOT_CLOSED, asked, "failed", exc_info=error)
        if failed is None:
            return answer
        if isinstance(failed, _THEIRS):
            raise failed
        with answered(self._asked(context)):  # of another middleware
            raise failed

    @asynccontextmanager
    async def _call(
        self, context: MiddlewareContext[Any], join: bool
    ) -> AsyncIterator[None]:
        """A call that is closed whole, when the request is cancelled too. From then on
        anyio cancels whatever is awaited, and so a connection would stay open."""
        closing = anyio.CancelScope()
        try:
            with closing:
                async with self.container.in_call(join=join):
                    try:
                        yield
                    except asyncio.CancelledError:
                        closing.deadline = anyio.current_time() + _TO_CLOSE
                        raise
                    finally:
                        closing.shield = True
        finally:
            if closing.cancel_called:
                log.error(_NOT_CLOSED, self._asked(context), "took too long")
        if closing.cancelled_caught:
            raise asyncio.CancelledError

    def _asked(self, context: MiddlewareContext[Any]) -> str:
        name = getattr(context.message, "name", None)
        return called(self.container, context.method, name)


def called(container: Container, method: str | None, name: Any) -> str:
    """What the log calls a request. Any name can be sent, so only one that is there."""
    what, kind = _NAMED.get(method, ("", None))
    if kind is not None and name in container.names(kind):
        return f"the {what} {name}"
    return str(method)


def _first(error: Exception) -> Exception:
    cause = error.__cause__ if isinstance(error, Failed) else None
    return cause if isinstance(cause, Exception) else error
