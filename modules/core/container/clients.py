"""The list of clients in one container: what each name stands for, and whether what is
connected is well.

A name leads to a type, and whatever that stands for by now is the client. When its type
has an ``@each``, the client ``broker`` has ``broker.orders`` and others beside it.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Iterator
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple

from ..errors import Unavailable
from ..registry.clients import Client, ClientOf
from ..registry.symbols import Label, label_of, type_of
from .each import NoSuchLabel, all_names, one_of
from .limit import held

if TYPE_CHECKING:
    from .container import Container
    from .meanings import Meaning, Meanings


class Health(NamedTuple):
    """How a client is. ``well`` is None when nothing says how to ask it."""

    well: bool | None
    error: BaseException | None = None
    seconds: float = 0.0


class Clients:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings
        self.left: dict[asyncio.Task[Health], str] = {}  # asked, and going on since

    def stands_for(self, client: ClientOf) -> tuple[Any, bool]:
        """The symbol of what ``client`` lists, and whether others are made as that is:
        it has no label, or had none before it was moved."""
        meanings = self.meanings
        for each in meanings._classifiers():
            if each.made == client.factory and each.stands_for and each.live:
                traced = meanings.changes.trace(each)
                symbol = traced.had[-1]  # what has the place of one that is gone
                return symbol, any(label_of(had) is None for had in traced.had)
        raise LookupError(client.__qualname__)  # it is registered with its client

    def one(self, key: Any) -> Any:
        """The symbol of ``broker.orders``, or None when ``key`` is no such name."""
        name, dot, label = (label_of(key) or "").partition(".")
        if type_of(key) is not Client or not dot:
            return None
        meaning = self.meanings._choose(Annotated[Client, Label(name)])
        kind = self._kind(meaning)
        return None if kind is None else Annotated[kind, Label(label)]

    def _kind(self, meaning: Meaning | None) -> Any:
        """The type that has an ``@each``, when ``meaning`` is the client that the
        others are made as."""
        factory = meaning.recipe.factory if meaning and meaning.recipe else None
        if not isinstance(factory, ClientOf):
            return None
        symbol, is_pattern = self.stands_for(factory)
        kind = type_of(symbol)
        return kind if is_pattern and self.meanings.eaches.of(kind) else None

    def there(self, labels: list[str]) -> list[str]:
        """Those of ``labels`` that something is behind, and each thing once: by the
        name that the app gives it, if it has one."""
        found: dict[Any, str] = {}
        for label in labels:
            key = Annotated[Client, Label(label)]
            try:
                meaning = self.meanings.anew(key)
            except NoSuchLabel:
                continue
            except Exception:  # noqa: BLE001 - whoever asks for it is told
                found[key] = label
                continue
            if meaning is not None:
                found.pop(meaning.symbol, None)
                found[meaning.symbol] = label
        return list(found.values())

    def made_many(self) -> Iterator[tuple[str, Any, ClientOf]]:
        """Each client that there can be many of, with its type."""
        for label in self.meanings.all_labels(Client):
            meaning = self.meanings._choose(Annotated[Client, Label(label)])
            if (kind := self._kind(meaning)) is not None:
                yield label, kind, meaning.recipe.factory  # type: ignore[union-attr]

    async def names(self, container: Container) -> list[str]:
        """Every client by name, those of every ``@each`` too, whose settings it
        reads."""
        names = container.names(Client)
        seen = set()
        for name in names:
            try:
                seen.add(self.meanings.anew(Annotated[Client, Label(name)]).symbol)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001 - as above
                continue
        for client, kind, _ in self.made_many():
            labels = set(container.names(kind))
            for label in await all_names(container, kind):
                symbol = Annotated[kind, Label(label)]
                if symbol not in seen and label not in labels:
                    seen.add(symbol)
                    names.append(f"{client}.{label}")
        return names

    def built(self, container: Container) -> dict[str, tuple[Any, Any]]:
        """Each client that is there by now, by name, with how to ask it. Builds and
        reads nothing."""
        there = {**container.values, **container.built, **container.overrides}
        found: dict[str, tuple[Any, Any]] = {}
        seen = set()
        for name in container.names(Client):
            key = Annotated[Client, Label(name)]
            try:
                meaning, chosen = self.meanings.of(key), self.meanings._choose(key)
            except Exception:  # noqa: BLE001 - what can't be told isn't built
                continue
            symbol = key if key in there else meaning and meaning.symbol
            if symbol in there:
                seen.add(symbol)
                recipe = chosen.recipe if chosen else None
                ping = getattr(recipe and recipe.factory, "ping", None)
                found[name] = there[symbol], ping
        for client, kind, factory in self.made_many():
            for symbol in list(container.built):
                if type_of(symbol) != kind or symbol in seen:
                    continue
                if one_of(self.meanings.built.get(symbol)) is not None:
                    seen.add(symbol)
                    name = f"{client}.{label_of(symbol)}"
                    found[name] = there[symbol], factory.ping
        return found


async def check_clients(
    container: Container, *, within: float = 5.0
) -> dict[str, Health]:
    """Asks every client that is connected by now whether it is well, all at once, and
    gives what each said by its name. Nothing is connected for it.

    One that doesn't answer ``within`` so many seconds isn't well, and neither is one
    that fails. No error is raised or logged: it is in the answer.
    """
    clients = container.meanings.clients
    found = clients.built(container)
    asks = {
        name: partial(_ping, thing, ping)
        for name, (thing, ping) in found.items()
        if ping is not None
    }
    answers = {name: Health(None) for name in found}
    return answers | await all_answer(asks, within, clients.left)


def _ping(thing: Any, ping: Any) -> Any:
    return getattr(thing, ping)() if isinstance(ping, str) else ping(thing)


class NoAnswer(Unavailable, TimeoutError):
    """It had the time to answer, and didn't."""


async def all_answer(
    asks: dict[str, Callable[[], Any]],
    within: float,
    left: dict[asyncio.Task[Health], str],
) -> dict[str, Health]:
    """Calls all of ``asks`` at once, and gives what each said by its name.

    One that goes on after it was told to end is in ``left``, and isn't asked again
    before it has: whoever asks every few seconds would pile them up.
    """
    still = set(left.values())
    answers = {
        name: Health(False, NoAnswer(f"{name} still hasn't answered the last time"))
        for name in asks
        if name in still
    }
    asked = {
        asyncio.create_task(_ask(ask)): name
        for name, ask in asks.items()
        if name not in still
    }
    if not asked:
        return answers
    try:
        await asyncio.wait(asked, timeout=within)
    finally:
        late = [task for task in asked if not task.done()]
        for task in late:
            task.cancel()
            left[task] = asked[task]  # also so that it isn't collected before
            task.add_done_callback(left.pop)
    for task, name in asked.items():
        if task in late:
            error = NoAnswer(f"{name} didn't answer within {within:g} seconds")
            answers[name] = Health(False, error, within)
        elif task.cancelled():
            answers[name] = Health(False, RuntimeError(f"{name} was cancelled"))
        else:
            answers[name] = task.result()
    return answers


async def _ask(ask: Callable[[], Any]) -> Health:
    began = monotonic()

    async def answer() -> Any:
        said = ask()
        return await said if inspect.isawaitable(said) else said

    error: BaseException | None
    try:
        said, error = await held(answer())
    except Exception as failed:  # noqa: BLE001 - it is the answer
        said, error = None, failed
    if error is None and said is False:
        error = Unavailable("it says that it isn't well")
    return Health(error is None, error, monotonic() - began)
