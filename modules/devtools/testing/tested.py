"""What the fixture ``testing`` is, and the app that it gives to a test."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar

from kubed.core import App, Client, Clients, ConfigService, Run, Workers

if TYPE_CHECKING:
    import pytest
    from typing_extensions import TypeForm

T = TypeVar("T")

# Seconds that each thing that a test left has to stop in, before the end of its loop
# cuts it off.
PATIENCE = 0.5

# What Python, the system and the tools around a test go by, and no app.
_KEPT = {
    *("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LANGUAGE", "TZ"),
    *("VIRTUAL_ENV", "LD_LIBRARY_PATH", "SSL_CERT_FILE", "SSL_CERT_DIR"),
    *("SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "USERPROFILE"),
    *("APPDATA", "LOCALAPPDATA", "PROGRAMDATA"),
}
_KEPT_FROM = ("PYTHON", "PYTEST_", "COV_", "COVERAGE_", "LC_", "DYLD_")


class Tested:
    """An app in a test. ``app`` is the app itself.

    An async test has ``get`` and ``run_async``, which go on in the loop of the test. A
    plain one has ``get_now`` and ``run``, in the app's own.
    """

    __test__ = False  # pytest takes a class of such a name for tests

    def __init__(self, app: App) -> None:
        self.app = app

    @property
    def config(self) -> ConfigService:
        return self.app.config

    async def get(self, kind: TypeForm[T], label: str | None = None) -> T:
        """What the container has of type ``kind``, with what it needs."""
        return await self.app.container.get(kind, label)

    async def run_async(self, *words: str | Callable[..., Any], **given: Any) -> int:
        """``app.run_async``: the exit code of a command, whose result is printed. One
        that holds is for a task, and ends when that is cancelled or by ``Run.stop``."""
        return await self.app.run_async(*words, **given)

    def get_now(self, kind: TypeForm[T], label: str | None = None) -> T:
        """``get`` for a plain test. What it gives is the one that ``run`` has."""
        return self.app._the_runner().run(self.app.container.get(kind, label))

    def run(self, *words: str | Callable[..., Any], **given: Any) -> int:
        """``app.run``: the exit code of a command."""
        return self.app.run(*words, **given)

    async def stop(self) -> None:
        """Stops what the test left running in this loop: servers, workers, and then the
        clients, which the others may need until then."""
        errors: list[Exception] = []
        for stop in await self._stops():
            patience = asyncio.timeout(PATIENCE)
            try:
                async with patience:
                    await stop()
            except Exception as error:  # noqa: BLE001 - the next is stopped all the same
                if not patience.expired():
                    errors.append(error)
        if errors:
            raise ExceptionGroup(f"what {self.app.name} left didn't stop well", errors)

    async def _stops(self) -> list[Callable[[], Awaitable[None]]]:
        box = self.app.container
        found: list[Callable[[], Awaitable[None]]] = []
        if (library := sys.modules.get("kubed.server")) is not None:
            module: Any = self.app.modules.loaded.get(library.ServerModule)
            for each in [*box.built.values(), *box.values.values()]:
                if module is not None and isinstance(each, library.Server):
                    found.append(partial(module.stop, each))
        found.append((await box.get(Workers)).stop_all)
        clients, names = await box.get(Clients), {}
        for name, state in clients.list().items():
            if state in ("made", "started"):
                names[id(await box.get(Client, name))] = name
        # Not those that the test has put in: a fake needs no way to stop.
        made = [names[id(e)] for e in box.built.values() if id(e) in names]
        return [*found, *(partial(clients.stop, name) for name in reversed(made))]

    def end(self) -> None:
        """The same in the app's own loop, if it has one, and the end of that."""
        if self.app._runner is not None:
            try:
                self.app._runner.run(self.stop())
            finally:
                self.app._drop()
                self.app._runner = None
        for each in self.app.container.values[Run].beside:
            each.told = True  # that of an async fixture was cut off with its loop


class Testing:
    """Takes an ``App`` into the test, as the fixture ``testing`` says."""

    __test__ = False

    def __init__(
        self,
        theirs: Mapping[str, str],
        monkeypatch: pytest.MonkeyPatch,
        at_the_end: Callable[[Callable[[], object]], None],
    ) -> None:
        self.tested: list[Tested] = []
        self._monkeypatch, self._at_the_end = monkeypatch, at_the_end
        self._env: list[str] = []
        for name, value in theirs.items():
            kept = name.upper() in _KEPT or name.upper().startswith(_KEPT_FROM)
            if not kept and os.environ.get(name) == value:
                monkeypatch.delenv(name)

    def __call__(
        self,
        app: App,
        fakes: Mapping[Any, Any] | None = None,
        /,
        *,
        env: Mapping[str, str] | None = None,
        **settings: Any,
    ) -> Tested:
        """``app`` with its modules loaded, and with each of ``fakes`` in the place of
        what it would get by that type:

            testing(app, {Router: FakeRouter()}, server={"port": 0})

        The other names are settings, as ``app.config["server"] = ...`` has them.
        ``env`` is what it finds in its environment, in the place of what an earlier one
        had.
        """
        for name in self._env:
            self._monkeypatch.delenv(name, raising=False)
        self._env = list(env or ())
        for name, value in (env or {}).items():
            self._monkeypatch.setenv(name, value)
        self.tested.append(tested := Tested(app))
        self._at_the_end(tested.end)
        if app.autoload:
            app.modules.load_all()
        for kind, fake in (fakes or {}).items():
            app.container.provide(kind, fake)
        for name, value in settings.items():
            app.config[name] = value
        return tested


@contextmanager
def put_back() -> Iterator[None]:
    """The log and the signals, as they are now. An app that got one keeps them."""
    numbers = signal.SIGTERM, signal.SIGINT
    before = {each: signal.getsignal(each) for each in numbers}
    try:
        yield
    finally:
        if (setup := sys.modules.get("kubed.core.logs.setup")) is not None:
            setup.LOGS.undo()
        for number, handler in before.items():
            if signal.getsignal(number) is not handler:
                signal.signal(number, handler)
