"""``Background``: what was started and goes on after the command that did it, until
somebody stops it. A worker is one, and a module can have another kind, such as what
listens on a port.

Nothing of the framework's stops one. So one that is still there when the process ends
is an error that names the line that started it, and what one ends with comes out of
``app.run`` (RULE-141, RULE-142).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import traceback
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from .errors import level_of
from .leaving import held
from .run import APP, Run, of_the_app

log = logging.getLogger("kubed.core")


class Background:
    """``work``, which goes on from here in a task of its own. It has the app, and
    nothing of whoever starts it, such as their trace or what was built for their call.

        self.tunnel = Background(
            self.dig, "tunnel", name, stop="`await tunnel.close()` in your last command"
        )

    ``kind`` and ``name`` are what it is called, and ``says`` is that in the log when
    it is something else. ``stop`` says how an app's own code ends it, for whoever
    forgot that. ``ended`` is called with its error once it has. ``past`` is the package
    whose lines aren't what started it, as a module's that does so for somebody.
    """

    def __init__(
        self,
        work: Callable[[], Awaitable[Any]],
        kind: str,
        name: str,
        *,
        stop: str,
        says: str = "",
        ended: Callable[[BaseException | None], None] | None = None,
        past: str = "kubed.core",
    ) -> None:
        self.kind, self.name, self.how_to_stop = kind, name, stop
        self.says = says or f"the {kind} {name}"
        self.told = False  # to stop, by whoever does that
        self.error: BaseException | None = None  # that it ended with
        self.shown = False  # and whether that came out somewhere
        self.awaited = False  # by somebody who raises that
        self.started_at = _asker(past)
        self._ended = ended
        app = APP.get()
        self._run: Run | None = app._run if app is not None else None
        context = of_the_app()
        self.task = asyncio.create_task(held(work()), name=self.says, context=context)
        self.task.add_done_callback(self._has_ended, context=context)
        if self._run is not None:
            self._run.beside.append(self)

    @property
    def running(self) -> bool:
        return not self.task.done()

    @property
    def forgotten(self) -> bool:
        """Nobody told it to stop, and it goes on, or did until its loop ended."""
        return self.running or (self._cut and not (self.told or self.shown))

    @property
    def _cut(self) -> bool:
        """Also when its work has heard that, and returned."""
        return self.task.cancelled() or self.task.cancelling() > 0

    async def over(self) -> None:
        """Returns when it has ended, and raises what it ended with, which is then said
        nowhere else."""
        self.awaited = True
        try:
            await asyncio.wait([self.task])
        finally:
            self.awaited = self.task.done()
        self.show()

    def show(self) -> None:
        """Raises what it ended with, unless that came out before."""
        error = self._how()
        if isinstance(error, Exception) and not self.shown:
            self.shown = True
            raise error

    async def cut(self) -> None:
        """Ends it there and then, and returns when it has."""
        self.task.cancel()
        await asyncio.wait([self.task])

    def started_in(self) -> str:
        """The function, the file and the line that started it."""
        at = self.started_at[-1]
        return f"{at.name} ({at.filename}:{at.lineno})"

    def _how(self) -> BaseException | None:
        if not self.task.cancelled():
            error = self.task.exception() or self.task.result()[1]
            if error is not None:
                return error
        if self._cut and not self.told:
            return RuntimeError(f"{self.says} was cancelled")
        return None

    def _has_ended(self, _task: Any) -> None:
        error = self._how()
        if isinstance(error, Exception) or self._run is None:
            self.error = error
        elif error is not None:
            self._run.stop(error)  # a SystemExit in a task would end the loop
        if self.error is None or self.shown:
            self._forget()
        elif not self.awaited:
            level = level_of(self.error, logging.ERROR)
            said = "%s has ended with an error. It was started in %s"
            log.log(level, said, self.says, self.started_in(), exc_info=self.error)
        if self._ended is not None:
            self._ended(error)

    def _forget(self) -> None:
        if self._run is not None and self in self._run.beside:
            self._run.beside.remove(self)


class LeftRunning(RuntimeError):
    """It runs, and only the app's own code knows when it is done with it."""


def left_running(name: str, beside: Iterable[Background]) -> LeftRunning | None:
    """What the process of the app ``name`` leaves behind. Its developer has to see
    that, so it is an error."""
    left = [each for each in beside if each.forgotten]
    if not left:
        return None
    kinds: dict[str, list[str]] = {}
    for each in left:
        kinds.setdefault(each.kind, []).append(each.name)
    which = " and ".join(named(kind, names) for kind, names in kinds.items())
    runs, them = ("runs", "it") if len(left) == 1 else ("run", "them")
    how = ", and ".join(dict.fromkeys(each.how_to_stop for each in left))
    error = LeftRunning(
        f"{name} has ended, and {which} still {runs}. Nothing stops {them} but the "
        f"app's own code: {how}"
    )
    for each in left:
        told = " and told to stop, and it goes on. It was started" if each.told else ""
        at = "".join(each.started_at.format())
        one = named(each.kind, [each.name])
        error.add_note(f"{one} was started{told} here:\n{at}".rstrip())
    return error


def named(kind: str, names: Iterable[str]) -> str:
    *some, last = names
    return f"the {kind}s {', '.join(some)} and {last}" if some else f"the {kind} {last}"


def _asker(past: str) -> traceback.StackSummary:
    """The line that started it, or that had the core or ``past`` do that."""
    frame: Any = sys._getframe(1)
    while frame.f_back is not None:
        name = frame.f_globals.get("__name__") or ""
        if name.partition(".")[0] != "asyncio" and not (
            _is_in(name, "kubed.core") or _is_in(name, past)
        ):
            break
        frame = frame.f_back
    frames = [(frame, frame.f_lineno)]
    return traceback.StackSummary.extract(iter(frames), lookup_lines=False)


def _is_in(name: str, package: str) -> bool:
    return name.startswith(f"{package}.") and not name.startswith(f"{package}.tests")
