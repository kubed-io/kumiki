"""How an app is used and ends, for a test of something else."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from typing import Any

import pytest


def end(app: Any) -> None:
    """Stops the workers and closes what was made, in the app's own loop. It has the
    time that there is after a signal."""
    from kubed.core import Workers
    from kubed.core.container.limit import LIMIT, Limit

    async def all_of_it() -> None:
        LIMIT.set(Limit(app._run.within))
        await (await app.container.get(Workers)).stop_all()
        await app.container.aclose()

    runner = app._the_runner()
    try:
        runner.run(all_of_it())
    finally:
        runner.close()
        app._drop.detach()
        app._runner = app._drop = None


def once(app: Any, *words: str, **given: Any) -> int:
    """One command, and then that."""
    try:
        return app.run(*words, **given)
    finally:
        end(app)


def again(app: Any) -> Any:
    """The same app as another process would have it, with the modules that were loaded.
    What one has read and made stays as it is for as long as it is there."""
    found = type(app)(
        app.name,
        file=app.container.meanings.file,
        autoload=app.autoload,
        version=app._version,
    )
    for each in app.modules.loaded:
        found.load(each)
    return found


def stop(app: Any) -> None:
    """Tells what runs to stop, from a thread of the test."""
    app._run.stop()


@pytest.fixture(autouse=True)
def every_app_ends(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A process that leaves something open ends with an error, and so would pytest."""
    if (module := sys.modules.get("kubed.core.app")) is None:
        yield
        return
    made: list[Any] = []
    init = module.App.__init__

    def remembered(self: Any, *args: Any, **given: Any) -> None:
        init(self, *args, **given)
        made.append(self)

    monkeypatch.setattr(module.App, "__init__", remembered)
    yield
    for app in made:
        if app._runner is not None:
            end(app)
