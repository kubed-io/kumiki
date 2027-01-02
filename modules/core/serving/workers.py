"""``Workers``: all of an app's workers, for whoever lists, starts and stops them."""

from __future__ import annotations

import asyncio
import inspect
from typing import Annotated, Any, NamedTuple

from ..background import named
from ..container.changes import APP, CORE
from ..container.container import Container
from ..errors import Missing
from ..interfaces import Worker
from ..registry.registry import provide, read_of
from ..registry.symbols import Label, label_of, type_of
from ..run import Run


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
        stop. An app with nothing else to do stays up by it:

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
        from .says import Says, say_unused  # which most apps have no use for

        run = await self._container.get(Run)
        says = Says(run, named("worker", given))

        async def work() -> None:
            run.holds = True
            says.serves()
            say_unused(self._container, given)
            for each in given.values():
                await each.start()
            ends = [asyncio.create_task(_over(each)) for each in given.values()]
            try:
                await asyncio.gather(*ends)
            finally:
                for each in ends:
                    each.cancel()

        try:
            await run.hold(work)
        finally:
            says.stopping()
            await run.finish(asyncio.gather(*map(_stop, given.values())))
            says.stopped()

    async def _get(self, name: str) -> Worker:
        return await self._container.get(self._symbol(name))

    def _symbol(self, name: str) -> Any:
        there = known_to(self._container)
        if name not in there:
            has = ", ".join(there) or "none"
            raise Missing(f"there is no worker {name!r}: there is {has}")
        return there[name].symbol


async def _over(worker: Worker) -> None:
    """Returns when it has ended by itself, and raises its error."""
    if (last := worker._last) is not None:
        await last.over()
        if last.told:  # by somebody who may start it again
            await asyncio.Event().wait()


async def _stop(worker: Worker) -> None:
    if (last := worker._last) is not None:
        last.awaited = True
        try:
            await worker.stop()
        except asyncio.CancelledError:  # nobody waits for it any longer
            await last.cut()
            raise
        last.show()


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
    was = {name for name, each in made_in(container) if each._last is not None}
    there = known_to(container).items()
    return [name for name, each in there if each.apps and name not in was]
