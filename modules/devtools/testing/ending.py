"""The end of an app in a test: what goes on is stopped, and nobody hears of it."""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Awaitable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from kubed.core import App, Clients
from kubed.core.run import APP

# Seconds that one thing has to end in, before it is cut off. An app has its own idea of
# that, and a test that hangs says nothing.
PATIENCE = 2.0


async def end(
    app: App, goes: asyncio.Task[Any] | None = None, fakes: Iterable[Any] = ()
) -> None:
    """Ends what goes on in this loop: the command that is the task ``goes``, the
    servers, the workers, and then the clients, which the others need until then. What
    goes wrong in that comes out at the end.

    A client among ``fakes`` is the test's, which has no need to say how it is stopped.
    """
    errors: list[Exception] = []
    theirs = {id(each) for each in fakes}
    APP.set(app)
    await asyncio.sleep(0)  # or one that was just called begins after it was told
    app._run.stop()
    if goes is not None and not goes.done():
        await _patient(asyncio.wait([goes]))
        goes.cancel()
    for module, server in _servers(app):
        with collected(errors):
            await _patient(module.stop(server))
    for each in [each for each in app._run.beside if each.running]:
        each.told = each.awaited = True
        with collected(errors):
            await _patient(each.cut())
            each.show()
    clients = app.container.built.get(Clients) or Clients(app.container)
    for each in reversed(clients._made()):
        if id(each.thing) not in theirs:
            with collected(errors):
                await _patient(clients.stop(each.name))
    if errors:
        raise ExceptionGroup(f"what was left of {app.name} didn't stop well", errors)


def end_now(app: App, fakes: Iterable[Any] = ()) -> None:
    """The same in the app's own loop, if it has one, and the end of that."""
    if app._run.going:  # in a thread of the test
        app._run.stop()
        until = time.monotonic() + PATIENCE
        while app._run.going:
            if time.monotonic() > until:
                raise RuntimeError(f"{app.name} still runs in a thread of the test")
            time.sleep(0.01)
    if (runner := app._runner) is None:
        return
    try:
        runner.run(end(app, fakes=fakes))
    finally:
        runner.close()
        app._drop.detach()
        app._runner = app._drop = None


def _servers(app: App) -> list[tuple[Any, Any]]:
    """Each server that there is, with the module that stops it if it was started."""
    if (library := sys.modules.get("kubed.server")) is None:
        return []
    module = app.modules.loaded.get(library.ServerModule)
    there = [*app.container.built.values(), *app.container.values.values()]
    servers = [each for each in there if isinstance(each, library.Server)]
    return [(module, each) for each in servers] if module is not None else []


async def _patient(ends: Awaitable[Any]) -> None:
    patience = asyncio.timeout(PATIENCE)
    try:
        async with patience:
            await ends
    except TimeoutError:
        if not patience.expired():
            raise


@contextmanager
def collected(errors: list[Exception]) -> Iterator[None]:
    """One that fails keeps no other from its end."""
    try:
        yield
    except Exception as error:  # noqa: BLE001 - they come out together
        errors.append(error)
