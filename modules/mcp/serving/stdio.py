"""MCP on standard input and output: the app's ``Server`` when a client starts it.

Nothing can end a read of standard input, and FastMCP would wait for one that is under
way when it is cancelled. So a thread of ours reads, and is left behind.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any, TypeVar

from fastmcp import FastMCP
from fastmcp.server.context import reset_transport, set_transport
from mcp_types import (
    ErrorData,
    JSONRPCError,
    JSONRPCNotification,
    JSONRPCRequest,
    JSONRPCResponse,
)

from kubed.core import Run
from kubed.server import Server
from kubed.server.task import answers, ended
from mcp.server.stdio import stdio_server
from mcp.shared.dispatcher import coerce_request_id
from mcp.shared.message import SessionMessage

from ..problems.edge import called
from .assembled import assembled
from .wire import Wire

if TYPE_CHECKING:
    from kubed.core import Container

T = TypeVar("T")

log = logging.getLogger("kubed.mcp")

# The seconds that what has begun has when it is told to stop, in an app without the
# setting ``server``. They are those of ``server.graceful_timeout`` too.
GRACEFUL = 15.0
# Then, until the client has read the last answer, and to end what was cut off.
_TO_READ = _TO_END = 1.0
# For what was asked right before the input ended, as when a shell pipes it in. A client
# that closes the input waits for the process to end, and not for long.
_AT_THE_END = 2.0

_LISTEN = "subscriptions/listen"  # its answer comes when the client ends it
_STOPPING = ErrorData(code=-32000, message="The server is stopping")


async def made(container: Container, run: Run, graceful: float) -> StdioServer | None:
    """The server of an app, or None when nobody put anything in it. It answers once it
    serves, and ``graceful`` is how long what has begun has when it stops.

    There is one client in the life of a process. So a second server can be made, for
    who needs it to stop it, and an error comes when it starts."""
    wire = None if Wire.taken else Wire()  # before anything that prints is built for it
    version = run.version() or "unknown"
    server = FastMCP(run.name, version=version, mask_error_details=True)
    try:
        if await assembled(container, server):
            return StdioServer(container, server, wire, graceful)
    except BaseException:
        if wire is not None:
            wire.give_back()
        raise
    if wire is not None:
        wire.give_back()
    return None


class StdioServer(Server):
    def __init__(
        self,
        container: Container,
        server: FastMCP,
        wire: Wire | None,
        graceful: float,
    ) -> None:
        self.server, self.graceful, self.wire = server, graceful, wire
        self.input = _Input(wire.input if wire else -1)
        self.output = _Output(wire.output if wire else -1, self._left)
        self.asked = _Asked(container)
        self._over = asyncio.get_running_loop().create_future()
        self._reads = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Returns once it reads what the client asks, so after FastMCP's lifespan has
        begun."""
        if self.wire is None:
            raise Wire.was_taken()
        self._task = asyncio.create_task(self._until_over(), name="stdio")
        await answers(self._task, self._reads)

    async def ended(self) -> None:
        """When the client has left."""
        if self._task is not None:
            await ended(self._task)

    async def _until_over(self) -> None:
        serving = asyncio.create_task(self._serve())
        ends = [serving, self._over]
        try:
            await asyncio.wait(ends, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not serving.done():
                serving.cancel()
                await asyncio.wait([serving], timeout=_TO_END)
        # A call in a thread can't be ended, and is left behind.
        if serving.done() and not serving.cancelled():
            serving.result()

    async def _serve(self) -> None:
        token = set_transport("stdio")
        try:
            async with (
                self.server.lifespan_context(),
                stdio_server(self.input.lines(), self.output) as (read, write),  # type: ignore[arg-type]
            ):
                theirs: Any = self.server._mcp_server
                self._reads.set()
                await theirs.run(
                    _Reading(read, write, self.asked),
                    _Writing(write, self.asked),
                    theirs.create_initialization_options(),
                )
        finally:
            reset_transport(token)

    async def stop(self) -> None:
        """Takes nothing new, and gives what has begun its time. Then it is as if the
        client had left."""
        if self._task is None:
            return
        self.asked.stopping = True
        for each in await self.asked.answered(self.graceful):
            log.error("%s was cut off: the app had to stop", each)
        self._left()
        asyncio.get_running_loop().call_later(_TO_READ, self._end)
        await self._task

    def _end(self) -> None:
        self.output.end()
        if not self._over.done():
            self._over.set_result(None)

    def _left(self) -> None:
        self.asked.forget()
        self.input.end()


class _Input:
    """The lines of ``file``, until it ends or somebody ends it here."""

    def __init__(self, file: int) -> None:
        self.file = file
        self.ended = False
        self._reading: asyncio.Future[bytes] | None = None

    def end(self) -> None:
        self.ended = True
        if self._reading is not None:
            self._reading.cancel()

    async def lines(self) -> AsyncIterator[str]:
        left = bytearray()
        while read := await self._read():
            at = len(left)
            left += read
            while (end := left.find(b"\n", at)) >= 0:
                yield left[:end].decode(errors="replace")
                del left[: end + 1]
                at = 0
        if left and not self.ended:  # the last one may have no end
            yield left.decode(errors="replace")

    async def _read(self) -> bytes:
        if self.ended:
            return b""
        self._reading = reading = _aside(os.read, self.file, 65536)
        await asyncio.wait([reading])
        if reading.cancelled() or reading.exception():  # as when a terminal has gone
            return b""
        return reading.result()


class _Output:
    """Writes to ``file``, as the SDK asks for it, until somebody ends it here: a client
    that doesn't read what was written would keep the server from ending."""

    def __init__(self, file: int, left: Callable[[], None]) -> None:
        self.file, self.left = file, left
        self.ended = False
        self._writing: asyncio.Future[None] | None = None

    def end(self) -> None:
        self.ended = True
        if self._writing is not None:
            self._writing.cancel()

    async def write(self, text: str) -> None:
        if self.ended:
            return
        self._writing = writing = _aside(self._write, text.encode())
        await asyncio.wait([writing])
        if not writing.cancelled() and writing.exception():  # the client has left
            self.ended = True
            self.left()

    def _write(self, data: bytes) -> None:
        left = memoryview(data)
        while left:
            left = left[os.write(self.file, left) :]

    async def flush(self) -> None:
        """It has left already."""


def _aside(function: Callable[..., T], *args: Any) -> asyncio.Future[T]:
    """What ``function`` gives, from a thread that nothing waits for: one of anyio's or
    of asyncio's would keep the process from ending while it waits for a client."""
    loop = asyncio.get_running_loop()
    given: asyncio.Future[T] = loop.create_future()

    def told(tell: Callable[[Any], None], what: Any) -> None:
        if not given.done():
            tell(what)

    def go() -> None:
        tell: Callable[[Any], None] = given.set_result
        what: Any = None
        try:
            what = function(*args)
        except OSError as error:
            tell, what = given.set_exception, error
        with suppress(RuntimeError):  # the loop is over
            loop.call_soon_threadsafe(told, tell, what)

    threading.Thread(target=go, daemon=True, name="kubed-mcp-stdio").start()
    return given


class _Asked:
    """What the client has asked for and has no answer to yet."""

    def __init__(self, container: Container) -> None:
        self.container = container
        self.stopping = False
        self._open: dict[Any, str] = {}
        self._none = asyncio.Event()
        self._none.set()

    def add(self, request: JSONRPCRequest) -> None:
        if request.method != _LISTEN:
            name = (request.params or {}).get("name")
            said = called(self.container, request.method, name)
            self._open[coerce_request_id(request.id)] = said
            self._none.clear()

    def done(self, number: Any) -> None:
        if number is not None:
            self._open.pop(coerce_request_id(number), None)
        if not self._open:
            self._none.set()

    def forget(self) -> None:
        """Nobody waits for it any longer."""
        self._open.clear()
        self._none.set()

    async def answered(self, within: float) -> list[str]:
        """Waits for that, and gives what has no answer even so."""
        with suppress(TimeoutError):
            async with asyncio.timeout(within):
                await self._none.wait()
        return [*self._open.values()]


class _Around:
    def __init__(self, stream: Any, asked: _Asked) -> None:
        self.stream, self.asked = stream, asked

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)

    async def __aenter__(self) -> Any:
        await self.stream.__aenter__()
        return self

    async def __aexit__(self, *error: Any) -> Any:
        return await self.stream.__aexit__(*error)


class _Reading(_Around):
    def __init__(self, stream: Any, answers: Any, asked: _Asked) -> None:
        super().__init__(stream, asked)
        self.answers = answers

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        while True:
            try:
                item = await self.stream.__anext__()
            except StopAsyncIteration:
                await self.asked.answered(_AT_THE_END)
                raise
            message = getattr(item, "message", None)
            if isinstance(message, JSONRPCRequest):
                if self.asked.stopping:
                    answer = JSONRPCError(jsonrpc="2.0", id=message.id, error=_STOPPING)
                    await self.answers.send(SessionMessage(answer))
                    continue
                self.asked.add(message)
            elif (
                isinstance(message, JSONRPCNotification)
                and message.method == "notifications/cancelled"  # it gets no answer
            ):
                self.asked.done((message.params or {}).get("requestId"))
            return item


class _Writing(_Around):
    async def send(self, item: Any) -> None:
        await self.stream.send(item)
        if isinstance(item.message, JSONRPCResponse | JSONRPCError):
            self.asked.done(item.message.id)
