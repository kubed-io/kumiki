"""``Loop``: the worker that ``@worker`` makes, round after round."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, ClassVar

from ..container.moments import between
from ..errors import KubedError, Unavailable, known, level_of
from ..interfaces.worker import Worker
from ..registry.symbols import held_by
from ..waiting import beside
from .rounds import Rounds

if TYPE_CHECKING:
    from ..container.container import Container

log = logging.getLogger("kubed.core")

_AFTER_A_FAILURE = 1.0  # seconds, for a worker that keeps no time of its own


@dataclass(frozen=True)
class RoundStarting:
    """A worker is about to go round. When a hook fails, the round has failed."""

    worker: str


@dataclass(frozen=True)
class RoundEnded:
    """A worker has gone round. ``error`` is why it failed, and a ``CancelledError``
    when the worker was told to stop while it waited."""

    to_the_last: ClassVar[bool] = True

    worker: str
    error: BaseException | None = None


class Loop(Worker):
    """Calls ``function`` round after round, with its needs filled for each. A round
    that fails is logged, and the next one comes. The needs are built on the event loop,
    and only the function is called in a thread, when it isn't async."""

    def __init__(
        self,
        container: Container,
        function: Any,
        name: str,
        every: Any = None,
        finish: bool = True,
    ) -> None:
        self.name = name
        self._container = container
        self._function = function
        self._every = every
        self._finishes = finish and every is not None  # the round that has begun
        self._over = asyncio.Event()
        self._waits = False  # for what needn't be finished
        self._rounds = Rounds(by_itself=every is None)

    def _begin(self) -> None:
        """Who starts it hears at once when nothing gives what the function needs."""
        for function in filter(callable, (self._function, self._every)):
            for _ in self._container._asked(function, None):
                pass
        self._over.clear()
        self._waits = False
        self._rounds = Rounds(by_itself=self._every is None)

    def end(self) -> None:
        """The round that has begun is finished, if it is to be. One that waits by
        itself may never end, and before a round nothing has begun."""
        self._over.set()
        if self._waits:
            self._cut()

    def wrong(self) -> KubedError | None:
        return super().wrong() or self._rounds.wrong()

    def not_yet(self) -> KubedError | None:
        return None if super().wrong() else self._rounds.not_yet()

    async def work(self) -> None:
        """Round after round. When the needs of the first one can't be met it ends with
        that error, unless what is missing is only out of reach for now."""
        every, begun = await self._seconds(), False
        rounds, box = self._rounds, self._container
        seen: set[type] = set()  # errors foreseen since the last round that worked
        rounds.every = every or 0.0

        def goes(kwargs: dict[str, Any]) -> Any:
            return beside(
                self._function, f"a round of the worker {self.name}", **kwargs
            )

        while not self._over.is_set():
            at, pause = monotonic(), 0.0
            rounds.begin()
            try:
                async with box.in_call():
                    with self._waiting():
                        kwargs = await box._arguments(
                            self._function, (), box._refuse_session
                        )
                    begun = True
                    if self._over.is_set():
                        return
                    rounds.needs_met()
                    with self._waiting(not self._finishes):
                        await between(
                            box,
                            partial(goes, kwargs),
                            RoundStarting(self.name),
                            lambda error=None: RoundEnded(self.name, error),
                        )
                if rounds.failed:
                    said = "%s works again, after %d rounds"
                    log.info(said, self.name, rounds.failed)
                rounds.end()
                seen.clear()
            except Exception as error:
                if not begun and not isinstance(error, Unavailable):
                    raise
                rounds.end(failed=True)
                _failed(self.name, error, seen)
                pause = _AFTER_A_FAILURE
            if every is not None:
                pause = max(0.0, at + every - monotonic())
            try:
                async with asyncio.timeout(pause):
                    await self._over.wait()
            except TimeoutError:
                pass

    async def _seconds(self) -> float | None:
        """From the start of one round to the next."""
        every = self._every
        if callable(every):
            with self._waiting():
                async with self._container.in_call():
                    every = held_by(await self._container.call(every))
            if not isinstance(every, int | float) or not every > 0:
                raise ValueError(
                    f"every of the worker {self.name} gave {every!r}, and not a number "
                    "of seconds above 0"
                )
        return every

    @contextmanager
    def _waiting(self, so: bool = True) -> Iterator[None]:
        """While what goes on may be cut off when it is told to end."""
        self._waits = so
        try:
            yield
        finally:
            self._waits = False


def _failed(name: str, error: Exception, seen: set[type]) -> None:
    """Logs why a round failed: a bug with its traceback, and what was foreseen in a
    line, once for each class until a round works. Not by its text, which can have a
    counter in it."""
    foreseen = known(error)
    if not foreseen:
        log.exception("a round of the worker %s failed", name)
    for each in foreseen:
        again = type(each) in seen
        level = logging.DEBUG if again else level_of(each, logging.WARNING)
        seen.add(type(each))
        log.log(level, "a round of the worker %s failed", name, exc_info=each)
