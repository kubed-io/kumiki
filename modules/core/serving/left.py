"""What an app's process leaves behind when it ends: a worker or a server that nobody
has stopped. Its developer has to see that, so it is an error."""

from __future__ import annotations

from typing import Any

from .workers import named, running


class LeftRunning(RuntimeError):
    """It runs, and only the app's own code knows when it is done with it."""


def is_running(app: Any) -> bool:
    return bool(running(app.container)) or any(each.running for each in app._served)


def left_running(app: Any) -> LeftRunning | None:
    workers = running(app.container)
    servers = [each for each in app._served if each.running]
    if not (workers or servers):
        return None
    which = [f"the server {each.name}" for each in servers]
    how = ["`await server.stop()`, with `server: Server`"] if servers else []
    if workers:
        which.insert(0, named(name for name, _ in workers))
        how.insert(0, "`await workers.stop_all()`, with `workers: Workers`")
    runs, them = ("runs", "it") if len(workers + servers) == 1 else ("run", "them")
    error = LeftRunning(
        f"{app.name} has ended, and {' and '.join(which)} still {runs}. Nothing stops "
        f"{them} but the app's own code: {', and '.join(how)}, in a command that its "
        "main function runs last, or in a hook"
    )
    left = [(named([n]), e._started_at, e._told) for n, e in workers]
    left += [(f"the server {e.name}", e.started_at, e.told) for e in servers]
    for name, started_at, was_told in left:
        at = "".join(started_at.format()) if started_at else ""
        told = " and told to stop, and it goes on. It was started" if was_told else ""
        error.add_note(f"{name} was started{told} here:\n{at}".rstrip())
    return error
