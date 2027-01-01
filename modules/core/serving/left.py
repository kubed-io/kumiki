"""What an app's process leaves behind when it ends: a worker that nobody has stopped.
Its developer has to see that, so it is an error."""

from __future__ import annotations

from ..container.container import Container
from .workers import named, running


class LeftRunning(RuntimeError):
    """A worker runs, and only the app's own code knows when it is done with it."""


def left_running(container: Container, app: str) -> LeftRunning | None:
    if not (left := running(container)):
        return None
    which = named(name for name, _ in left)
    runs, them = ("runs", "it") if len(left) == 1 else ("run", "them")
    error = LeftRunning(
        f"{app} has ended, and {which} still {runs}. Nothing stops {them} but the "
        "app's own code: `await workers.stop_all()`, with `workers: Workers`, in a "
        "command that its main function runs last, or in a hook"
    )
    for name, each in left:
        at = "".join(each._started_at.format()) if each._started_at else ""
        told = " and told to stop, and it goes on. It was started" if each._told else ""
        error.add_note(f"{named([name])} was started{told} here:\n{at}".rstrip())
    return error
