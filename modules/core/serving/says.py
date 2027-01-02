"""What the log has of an app that is there to go on: what it serves, why that is
stopped, and when it has (RULE-75). And what of the app's own nothing will use."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import timedelta
from time import monotonic

from ..background import named
from ..container.container import Container
from ..container.forgotten import forgotten
from ..run import Run
from .workers import never_started

log = logging.getLogger("kubed.core")


class Says:
    """The lines about ``what``, such as its workers, or what listens on a port."""

    def __init__(self, run: Run, what: str) -> None:
        self._run, self._what = run, what
        self._since: float | None = None
        self._told = 0.0

    def serves(self) -> None:
        self._since = monotonic()
        app = " ".join(filter(None, (self._run.name, self._run.version())))
        log.info("%s serves %s", app, self._what)

    def stopping(self) -> None:
        """This and ``stopped`` say nothing of what never came to serve."""
        self._told = monotonic()
        if self._since is not None:
            log.info("stopping %s: %s", self._what, self._run.reason)

    def stopped(self) -> None:
        if self._since is not None:
            log.info(
                "stopped %s, after %.1f s. It had served for %s",
                *(self._what, monotonic() - self._told),
                timedelta(seconds=round(self._told - self._since)),
            )


def say_unused(container: Container, used: Iterable[str] = ()) -> None:
    """For a command that holds, so that nobody waits in vain for a class that is in no
    container, or for a worker that nothing has started. ``used`` are those that the
    command itself starts."""
    if why := forgotten(container.meanings):
        log.warning("%s", why)
    if left := [each for each in never_started(container) if each not in used]:
        log.info("nothing has started %s", named("worker", left))
