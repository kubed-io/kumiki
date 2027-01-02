"""How an app is used and ends, for a test of something else."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from typing import Any

import pytest

from kubed.config.module import ConfigModule
from kubed.core.logs.section import Logging
from kubed.core.registry import registry

# The core's own setting, for a test that has those of its own alone.
OURS = next(c for c in registry.CLASSIFIERS if getattr(c, "definition", 0) is Logging)


def end(app: Any) -> None:
    """Stops what goes on beside the commands, in the app's own loop, and ends that."""

    async def all_of_it() -> None:
        from kubed.core import Workers

        await (await app.container.get(Workers)).stop_all()
        for each in [*app._run.beside]:
            each.told = True
            await each.cut()

    runner = app._the_runner()
    try:
        runner.run(all_of_it())
    finally:
        runner.close()
        app._drop.detach()
        app._runner = app._drop = None


def once(app: Any, *words: str, **given: Any) -> int:
    """One command, and the end of the app."""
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
def every_app_ends(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """A process that leaves a worker running ends with an error, and so would pytest.

    Each app of a test reads its settings by ``kubed-config``, as one that loads what is
    installed does. One that loads nothing by itself has to name it otherwise, and with
    the mark ``core_alone`` it isn't there."""
    if (module := sys.modules.get("kubed.core.app")) is None:
        yield
        return
    made: list[Any] = []
    init = module.App.__init__

    def remembered(self: Any, *args: Any, **given: Any) -> None:
        init(self, *args, **given)
        made.append(self)
        if request.node.get_closest_marker("core_alone") is None:
            self.load(ConfigModule)

    monkeypatch.setattr(module.App, "__init__", remembered)
    yield
    for app in made:
        if app._runner is not None:
            end(app)
