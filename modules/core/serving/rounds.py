"""How a worker goes: what ``Serving`` writes down of its rounds, and what that means
for whoever asks whether the app can do its work."""

from __future__ import annotations

import logging
from time import monotonic
from typing import ClassVar

from ..errors import Unavailable
from ..registry.running import Worker

# A round that takes this many times what is usual hangs.
_TIMES = 3
_AT_LEAST = 10.0  # seconds, so that one of a moment isn't late by a hiccup
# After a failure, how long the next round of a worker that waits by itself has to go on
# before it is believed. It never ends, and may only be on its way to fail again.
_BELIEVED_AFTER = 10.0


class OfWorker(Unavailable):
    """Why a worker isn't doing its work."""


class NotYet(OfWorker):
    """It hasn't finished a round without an error since the app started."""


class RoundFailed(OfWorker):
    """Its last round ended with an error, which is in the log."""


class Late(OfWorker):
    """Its round goes on for much longer than it should."""

    log_level: ClassVar[int | None] = logging.WARNING  # nothing else says so


class Rounds:
    """The rounds of one worker."""

    def __init__(self, worker: Worker) -> None:
        self.name = worker.name
        self.by_itself = worker.every is None  # it waits, and a round may never end
        self.every = 0.0
        self.failed = 0  # those since the last one that worked
        self._worked = False
        self._longest = 0.0  # of those that worked
        self._since: float | None = None  # when the one under way began
        self._met: float | None = None  # and when its needs were there

    def begin(self) -> None:
        self._since, self._met = monotonic(), None

    def needs_met(self) -> None:
        self._met = monotonic()

    def end(self, *, failed: bool = False) -> None:
        if failed:
            self.failed += 1
        elif self._since is not None:
            self._worked, self.failed = True, 0
            self._longest = max(self._longest, monotonic() - self._since)
        self._since = self._met = None

    def wrong(self) -> OfWorker | None:
        """Why the worker isn't doing its work, or None when it is."""
        now = monotonic()
        if self.by_itself and self._met is not None:
            if not self.failed or now - self._met > _BELIEVED_AFTER:
                return None
        elif not self.by_itself and self._since is not None:
            usual = max(self.every, self._longest, _AT_LEAST)
            if now - self._since > _TIMES * usual:
                return Late("its round goes on for much longer than it should")
        if self.failed:
            return RoundFailed("its last round failed")
        if self._worked:
            return None
        return self._first()

    def not_yet(self) -> OfWorker | None:
        """Whether the first round is still to come or under way. A failed
        one counts: the worker goes on by itself once what was missing is there."""
        met = self.by_itself and self._met is not None
        return None if self._worked or self.failed or met else self._first()

    def _first(self) -> OfWorker:
        what = "got what it needs" if self.by_itself else "finished a round"
        return NotYet(f"it hasn't {what} yet")
