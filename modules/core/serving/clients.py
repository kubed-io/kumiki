"""``Clients``: all that an app talks to, for whoever starts, stops and asks them."""

from __future__ import annotations

import asyncio
import inspect
import logging
from contextvars import Context
from functools import partial
from typing import Annotated, Any, Literal

from ..container.clients import MadeClient
from ..container.container import Container
from ..container.limit import held
from ..errors import Missing, Miswired
from ..registry.clients import Client
from ..registry.registry import provide
from ..registry.symbols import SINGLETON, Label
from .health import Health, all_answer

log = logging.getLogger("kubed.core")

State = Literal["not made", "made", "started", "stopped"]


@provide
class Clients:
    """The clients of an app by name, as ``@client`` has them.

        @command
        async def setup(clients: Clients):
            await clients.start_all()

    Nothing calls it but the app's own code. It knows what was done here: a client that
    somebody started by its own method is ``made`` for it.
    """

    def __init__(self, container: Container) -> None:
        self._container = container
        self._lives: dict[int, _Life] = {}  # by the client's id, which it holds
        self._left: dict[asyncio.Task[Health], str] = {}  # asked, and going on since

    def list(self) -> dict[str, State]:
        """Each by name, and what it is by now. One that has nothing to start stays
        ``made``, which is all that it has to be. Those of an ``@each`` are here once
        they are made, since their names are in settings."""
        there: dict[str, State] = {}
        for name in self._container.names(Client):
            there[name] = "not made"
        for each in self._made():
            there[each.name] = self._life(each).state
        return there

    async def start(self, name: str) -> None:
        """Makes it, if nobody has, and starts it, if there is a way to. One that was
        started is left as it is."""
        await self._start(await self._get(name))

    async def stop(self, name: str) -> None:
        """One that isn't made, was stopped or has no way to is left as it is."""
        symbol = self._container.meanings.clients.symbol(name)
        for each in self._made():
            if each.symbol == symbol:
                await self._stop(each)

    async def start_all(self) -> None:
        """Makes and starts all that there are, one after another, and each after those
        that it was made with. One that fails keeps no other from it, and the errors
        come together at the end, as an ``ExceptionGroup``."""
        errors: list[Exception] = []
        tried: set[int] = set()
        for name in await self._container.all_names(Client):
            try:
                if self._is_shared(name):
                    await self._container.get(Client, name)
            except Exception as error:  # noqa: BLE001 - it comes out below
                errors.append(error)
            for each in self._made():
                if id(each.thing) not in tried:
                    tried.add(id(each.thing))
                    await _collected(self._start(each), each.name, errors)
        if errors:
            raise ExceptionGroup("not all clients have started", errors)

    async def stop_all(self) -> None:
        """Stops all that are made, whoever started them, one after another. The one
        that was made last is first, so each still has what it was made with. One that
        fails keeps no other from it, and the errors come together at the end."""
        errors: list[Exception] = []
        for each in reversed(self._made()):
            await _collected(self._stop(each), each.name, errors)
        if errors:
            raise ExceptionGroup("not all clients have stopped", errors)

    async def ping_all(self, *, within: float = 5.0) -> dict[str, Health]:
        """Asks all that are made, and weren't stopped, whether they are well, and gives
        what each said by its name. They are asked at once, and none is made for it.

        One that doesn't answer ``within`` so many seconds isn't well, and neither is
        one that fails. No error is raised or logged: it is in the answer.
        """
        there = [each for each in self._made() if self._life(each).state != "stopped"]
        asks = {
            each.name: partial(way, each.thing)
            for each in there
            if (way := _way(each, "ping")) is not None
        }
        answers = {each.name: Health(None) for each in there}
        return answers | await all_answer(asks, within, self._left)

    def _made(self) -> list[MadeClient]:
        return self._container.meanings.clients.made(self._container)

    def _life(self, client: MadeClient) -> _Life:
        return self._lives.setdefault(id(client.thing), _Life(client.thing))

    def _is_shared(self, name: str) -> bool:
        key = Annotated[Client, Label(name)]
        return self._container.lifetime_of(key) in (SINGLETON, None)

    async def _get(self, name: str) -> MadeClient:
        if not self._is_shared(name):
            raise Miswired(
                f"the client {name} is made for one call or session, so whoever uses "
                "it starts it"
            )
        thing = await self._container.get(Client, name)
        for each in self._made():
            if each.thing is thing:
                return each
        raise Missing(f"the client {name} isn't there: what makes it gives none")

    async def _start(self, client: MadeClient) -> None:
        await self._life(client).turn("started", client, _way(client, "start"))

    async def _stop(self, client: MadeClient) -> None:
        await self._life(client).turn("stopped", client, _way(client, "stop"))


def _way(client: MadeClient, what: str) -> Any:
    """What to call with the client to start, stop or ping it, or None."""
    given = client.of.ways[what] if client.of else None
    if given is None:
        # Of its class, as some objects answer for any name.
        given = what if callable(getattr(type(client.thing), what, None)) else None
    if isinstance(given, str):
        return lambda thing: getattr(thing, given)()
    return given


async def _collected(step: Any, name: str, errors: list[Exception]) -> None:
    try:
        await step
    except Exception as error:  # noqa: BLE001 - the next has its turn all the same
        error.add_note(f"In the client {name}")
        errors.append(error)


class _Life:
    """What became of one client here. It is started or stopped in a task of its own,
    which has nothing of whoever asks: what it leaves running is for all (RULE-38)."""

    def __init__(self, thing: Any) -> None:
        self.thing = thing
        self.state: State = "made"
        self._turns: tuple[State, asyncio.Task[Any]] | None = None  # goes on now
        self._waiting = 0

    async def turn(self, to: State, client: MadeClient, way: Any) -> None:
        """Whoever asks for what goes on already has its result, and for the other
        waits until it is over. When nobody waits any more it is cancelled."""
        while self._turns and (self._turns[0] != to or self._turns[1].cancelling()):
            await asyncio.wait([self._turns[1]])
        if self._turns is None:
            if way is None and (self.state, to) == ("stopped", "started"):
                self.state = "made"  # which is all that it has to be
            if way is None or self.state == to:
                return
            task = asyncio.create_task(
                held(_called(way, self.thing)), context=Context()
            )
            self._turns = to, task
            task.add_done_callback(partial(self._turned, to, client.name))
        task = self._turns[1]
        self._waiting += 1
        try:
            await asyncio.wait([task])
        finally:
            self._waiting -= 1
            if not self._waiting:
                task.cancel()
        if task.cancelled():
            raise RuntimeError(f"the client {client.name} was cancelled")
        if (leaving := task.result()[1]) is not None:
            raise leaving

    def _turned(self, to: State, name: str, task: asyncio.Task[Any]) -> None:
        self._turns = None
        if not task.cancelled() and not task.exception() and not task.result()[1]:
            self.state = to
            log.info("the client %s has %s", name, to)


async def _called(way: Any, thing: Any) -> Any:
    said = way(thing)
    return await said if inspect.isawaitable(said) else said
