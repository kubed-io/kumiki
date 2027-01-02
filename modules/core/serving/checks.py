"""``Checks``: whether the app is alive, has started and can do its work.

What asks is an edge: ``kubed.http`` has an endpoint for each. What is asked is the same
whatever the edge is, so it is here: the workers that were started, the clients that are
made, and the app's own checks, which are hooks on a moment.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from ..container.container import Container
from ..errors import KubedError, Unavailable, known, level_of
from ..interfaces.worker import OfWorker
from ..registry.registry import provide
from ..registry.symbols import name_of
from ..run import Run, of_the_app
from .clients import Clients
from .health import Health, all_answer
from .workers import started

log = logging.getLogger("kubed.core")

# Kubernetes waits for 1 second, unless it is told otherwise. Its answer has to be there
# by then, or nobody sees which check it was.
WITHIN = 0.8


@dataclass(frozen=True)
class Live:
    """Somebody asks whether the app is alive. A hook that raises says that it isn't,
    and then it is killed and started again. So it is for what only that can mend, and
    never for something outside that is down."""


@dataclass(frozen=True)
class Started:
    """Somebody asks whether the app has finished starting. A hook that raises says that
    it hasn't. Once all is well, nobody asks again. Who doesn't start in time is killed,
    so it is never for something outside that is down."""


@dataclass(frozen=True)
class Ready:
    """Somebody asks whether the app can do its work now. A hook that raises, or returns
    ``False``, says that it can't:

        @hook(Ready)
        async def has_room(disk: Disk):
            if disk.free() < 1_000_000:
                raise Unavailable("the disk is full")

    What it needs is built for it, a client too. The workers that were started, and the
    clients that are made, are asked anyway.
    """


_SAID = {Live: "alive", Started: "started", Ready: "ready"}


@provide
class Checks:
    """Asks, and gives each check by name with whether it is well. Why one isn't goes to
    the log alone, once until it changes.

        @api.get("/ready")
        async def ready(checks: Checks):
            found = await checks.ready()
            ...

    All are asked at once, and one that doesn't answer ``within`` so many seconds isn't
    well. Whoever asks while the same is being asked gets the same answer.
    """

    def __init__(self, container: Container, clients: Clients) -> None:
        self._container, self._clients = container, clients
        self._asking: dict[type, asyncio.Task[dict[str, bool]]] = {}
        self._left: dict[type, dict[asyncio.Task[Health], str]] = {
            moment: {} for moment in _SAID
        }
        self._seen: dict[type, dict[str, set[type]]] = {}  # what the log has by now
        self._started = False

    async def live(self, *, within: float = WITHIN) -> dict[str, bool]:
        """Nothing but the app's own checks: that this runs says the rest."""
        return await self._shared(Live, within)

    async def started(self, *, within: float = WITHIN) -> dict[str, bool]:
        """Whether each worker that was started has been round once, well or not, and
        the hooks on ``Started``, until all of it was so. After that it is empty.
        Nothing outside the app has a say: whoever asks may kill what doesn't start, and
        that mends none."""
        return {} if self._started else await self._shared(Started, within)

    async def ready(self, *, within: float = WITHIN) -> dict[str, bool]:
        """Each worker that was started and each client that is made, unless it was
        stopped, and each hook on ``Ready``. An app that is told to stop isn't ready,
        whatever they say."""
        if not self._stopping:
            found = await self._shared(Ready, within)
            if not self._stopping:
                return found
        return {"stopping": False}

    @property
    def _stopping(self) -> bool:
        run = self._container.values.get(Run)  # the one under way: this is for all
        return run is not None and run.told

    async def _shared(self, moment: type, within: float) -> dict[str, bool]:
        """One that gives up doesn't end it for the others. It has nothing of whoever
        asked first, such as their trace or what was built for their request."""
        asking = self._asking.get(moment)
        if asking is None:
            asking = asyncio.create_task(
                self._ask(moment, within), context=of_the_app()
            )
            self._asking[moment] = asking
            asking.add_done_callback(lambda _: self._asking.pop(moment, None))
        await asyncio.wait([asking])
        return dict(asking.result())

    async def _ask(self, moment: type, within: float) -> dict[str, bool]:
        wrong: dict[str, BaseException | None] = {}
        asks = [all_answer(self._hooks(moment), within, self._left[moment])]
        if moment is not Live:
            for name, worker in started(self._container):
                is_wrong = worker.wrong if moment is Ready else worker.not_yet
                wrong[_free(f"worker {name}", wrong)] = is_wrong()
        if moment is Ready:
            asks.append(self._of_clients(within))
        for answers in await asyncio.gather(*asks):
            for name, health in answers.items():
                wrong[name] = health.error
        self._log(moment, wrong)
        found = {name: error is None for name, error in wrong.items()}
        if moment is Started and all(found.values()):
            self._started = True
        return found

    def _hooks(self, moment: type) -> dict[str, Callable[[], Any]]:
        box, told = self._container, moment()
        asks: dict[str, Callable[[], Any]] = {}
        for each in box.hooks.all(told, box._there()):
            name = name_of(each.function).rpartition("<locals>.")[2]
            asks[_free(name, asks)] = partial(box._tell_one, each.function, told)
        return asks

    async def _of_clients(self, within: float) -> dict[str, Health]:
        found = {}
        for name, health in (await self._clients.ping_all(within=within)).items():
            if health.well is None:  # nothing says how to ask it
                continue
            error = health.error
            if error is not None and not isinstance(error, KubedError):
                down = Unavailable("it isn't well")
                down.__cause__ = error
                health = health._replace(error=down)
            found[f"client {name}"] = health
        return found

    def _log(self, moment: type, wrong: dict[str, BaseException | None]) -> None:
        """Why something isn't well, each kind of error once until it is well. Not by
        its text, which can have a counter in it."""
        before = self._seen.get(moment, {})
        now = self._seen[moment] = {}
        for name, error in wrong.items():
            seen = before.get(name, set())
            if error is None:
                if seen:
                    log.info("%s is well now", name)
                continue
            foreseen = known(error)
            kinds: set[type] = {type(each) for each in foreseen or [error]}
            if not kinds <= seen:
                # That a round failed is in the log already, and so is that it began.
                place = logging.INFO if isinstance(error, OfWorker) else logging.WARNING
                levels = [level_of(each, place) for each in foreseen or [error]]
                log.log(max(levels), "not %s: %s", _SAID[moment], name, exc_info=error)
            now[name] = seen | kinds


def _free(name: str, taken: dict[str, Any]) -> str:
    """``name``, with a number when something else has it."""
    number, free = 1, name
    while free in taken:
        number += 1
        free = f"{name} {number}"
    return free
