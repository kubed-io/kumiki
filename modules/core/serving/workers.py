"""``Workers``: all of an app's workers, for whoever lists, starts and stops them."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterable
from typing import Annotated, Any, NamedTuple

from ..container.changes import APP, CORE
from ..container.container import Container
from ..errors import Missing
from ..interfaces import Server, Worker
from ..registry.registry import provide, read_of
from ..registry.symbols import Label, label_of, type_of


@provide
class Workers:
    """The workers of an app by name, and whether each runs.

        @command
        async def stop(workers: Workers):
            await workers.stop_all()

    The name of one is its label, or that of its class when it has none. One is made
    when it is started, and not before.
    """

    def __init__(self, container: Container) -> None:
        self._container = container

    def list(self) -> dict[str, bool]:
        """Each by name, and whether it runs."""
        there = {name: each.running for name, each in made_in(self._container)}
        return dict.fromkeys(known_to(self._container), False) | there

    async def start(self, name: str) -> None:
        await (await self._get(name)).start()

    async def stop(self, name: str) -> None:
        """Returns when what it had begun is finished."""
        for each, worker in made_in(self._container):
            if each == name:
                await worker.stop()
                return
        self._symbol(name)  # or there is none of that name

    async def start_all(self) -> None:
        """One after another, as they are listed. An error ends that."""
        for name in known_to(self._container):
            await self.start(name)

    async def stop_all(self) -> None:
        """All at once, so that it takes as long as the one that takes longest."""
        stops = (each.stop() for _, each in running(self._container))
        for error in await asyncio.gather(*stops, return_exceptions=True):
            if isinstance(error, BaseException):
                raise error

    async def run(self, *names: str) -> None:
        """Starts all, or those that are named, and stops them when the app is told to
        stop. An app that has no server stays up by it:

            @command
            async def work(workers: Workers):
                await workers.run()

        It ends earlier when one of them ends with an error, which comes out, or when
        each has done all that it was for."""
        given = {name: await self._get(name) for name in names or self.list()}
        if not given:
            raise Missing(
                "there is no worker to run: nothing that is imported has @worker"
            )
        await _Running(given).serve()

    async def _get(self, name: str) -> Worker:
        return await self._container.get(self._symbol(name))

    def _symbol(self, name: str) -> Any:
        there = known_to(self._container)
        if name not in there:
            has = ", ".join(there) or "none"
            raise Missing(f"there is no worker {name!r}: there is {has}")
        return there[name].symbol


class _Running(Server):
    """Workers in the place of a server, for who has none."""

    def __init__(self, workers: dict[str, Worker]) -> None:
        self.workers = workers
        self.says = named(workers)
        self._stopping = False

    async def serve(self) -> None:
        ends: list[asyncio.Task[None]] = []
        failed: Exception | None = None
        try:
            try:
                for each in self.workers.values():
                    each._awaited = True
                    await each.start()
                    ends.append(asyncio.create_task(self._over(each)))
                await asyncio.wait(ends, return_when=asyncio.FIRST_EXCEPTION)
            except Exception as error:  # noqa: BLE001 - the others finish first
                failed = error
            await self.stop()
        except asyncio.CancelledError:  # there is no time left
            for each in self.workers.values():
                each._told = True
                each._cut()
            raise
        finally:
            for end in ends:
                end.cancel()
            for each in self.workers.values():
                each._awaited, each._shown = False, True
        errors = [each._error for each in self.workers.values() if each._error]
        if failed or errors:
            raise failed or errors[0]

    async def _over(self, worker: Worker) -> None:
        """Until it has ended by itself."""
        await worker._ended()
        if worker._error is not None:
            raise worker._error
        if worker._told and not self._stopping:  # by somebody who may start it again
            await asyncio.Event().wait()

    async def stop(self) -> None:
        self._stopping = True
        await asyncio.gather(*(each.stop() for each in self.workers.values()))


class Known(NamedTuple):
    """A worker that there is, made or not. ``apps`` is whether the app has put it
    there, and not a module."""

    symbol: Any
    apps: bool


def known_to(container: Container) -> dict[str, Known]:
    """Each by its name. None is made for it."""
    meanings = container.meanings
    own, found = meanings.there_are(Worker)
    there: dict[str, Known] = {}
    for label in container.names(Worker):
        symbol = Annotated[Worker, Label(label)]
        ranks = map(meanings._rank, found.get(symbol, ()))
        apps = symbol in own or max(ranks, default=CORE) >= APP
        there[label] = Known(symbol, apps)
    for symbol in (*container.values, *container.recipes):
        if _is_worker(symbol) and label_of(symbol) is None:
            there[type_of(symbol).name] = Known(symbol, True)
    for each in meanings._classifiers():
        if each.wraps or not (each.live and each.stands_for):
            continue
        if not _is_worker(read_of(each)):
            continue
        traced = meanings.changes.trace(each)
        symbol, label = traced.symbol, label_of(traced.symbol)
        if traced.gone is not None or (type_of(symbol) is Worker and label):
            continue
        cls = each.made if _is_worker(each.made) else type_of(symbol)
        known = Known(symbol, meanings._rank(traced) >= APP)
        there.setdefault(label or cls.name, known)
    return there


def _is_worker(symbol: Any) -> bool:
    cls = type_of(symbol)
    return inspect.isclass(cls) and issubclass(cls, Worker)


def made_in(container: Container) -> list[tuple[str, Worker]]:
    """Those that somebody has asked for, each with its name."""
    kept = (container.values, container.overrides, container.built)
    found = {
        id(thing): (symbol, thing)
        for things in kept
        for symbol, thing in things.items()
        if isinstance(thing, Worker)
    }
    if not found:  # as in most apps, and a probe asks often
        return []
    names = {each.symbol: name for name, each in known_to(container).items()}
    return [(names.get(s) or label_of(s) or w.name, w) for s, w in found.values()]


def running(container: Container) -> list[tuple[str, Worker]]:
    return [(name, each) for name, each in made_in(container) if each.running]


def started(container: Container) -> list[tuple[str, Worker]]:
    """Those that somebody started and nobody stopped, whether they run or have ended
    with an error."""
    there = made_in(container)
    return [(name, each) for name, each in there if each.running or each._error]


def never_started(container: Container) -> list[str]:
    """The names of the app's own that nobody has started. A module's is for who knows
    that module."""
    was = {name for name, each in made_in(container) if each._started_at is not None}
    there = known_to(container).items()
    return [name for name, each in there if each.apps and name not in was]


def unseen(container: Container) -> list[BaseException]:
    """What workers have ended with and has come out nowhere but in the log, once."""
    found = []
    for _, each in made_in(container):
        if each._error is not None and not each._shown:
            each._shown = True
            found.append(each._error)
    return found


def named(names: Iterable[str]) -> str:
    *some, last = names
    return f"the workers {', '.join(some)} and {last}" if some else f"the worker {last}"
