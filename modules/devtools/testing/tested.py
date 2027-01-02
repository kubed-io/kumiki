"""``Testing``, which the fixture ``testing`` is, and the app that it gives to a test.

This folder is the one place outside the core that goes by ``App``'s own parts: how a
command lives in a loop, and the loop that an app has for itself.
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections.abc import AsyncIterator, Awaitable, Mapping
from contextlib import asynccontextmanager
from contextvars import copy_context
from typing import TYPE_CHECKING, Any, TypeVar

from kubed.core import App, Arguments, Command, ConfigService
from kubed.core.run import APP, SIGNALS

from .ending import collected, end, end_now

if TYPE_CHECKING:
    import pytest
    from typing_extensions import TypeForm

T = TypeVar("T")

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

    An async test has ``get`` and ``call``, which go on in the loop of the test. A plain
    one has ``get_now`` and ``run``, in the app's own.
    """

    __test__ = False  # pytest takes a class of such a name for tests

    def __init__(self, app: App, fakes: Mapping[Any, Any]) -> None:
        self.app, self.fakes = app, fakes
        self.goes: asyncio.Task[Any] | None = None  # the command that was called last

    @property
    def config(self) -> ConfigService:
        return self.app.config

    def run(self, *words: str, **given: Any) -> int:
        """``app.run``: the exit code of a command."""
        self._check(False, "await app.call(...)")
        return self.app.run(*words, **given)

    def call(self, *words: str, **given: Any) -> asyncio.Task[Any]:
        """Runs a command as ``app.run`` does, with its hooks and until it is told to
        stop, and gives what it returns. Nothing is printed.

        It has begun when this returns. So one that goes on is not awaited at once:

            serving = app.call("serve")
        """
        self._check(True, "app.run(...)")
        if self.goes is not None and not self.goes.done():
            raise RuntimeError(f"{self.app.name} is running already")
        self._get_ready(words)
        self.goes = asyncio.create_task(self._call(words, given))
        return self.goes

    def get(self, kind: TypeForm[T], label: str | None = None) -> Awaitable[T]:
        """What the container has of type ``kind``, with what it needs."""
        self._check(True, "app.get_now(...)")
        self._get_ready()
        return self.app.container.get(kind, label)

    def get_now(self, kind: TypeForm[T], label: str | None = None) -> T:
        """The same for a plain test. What it gives is the one that ``run`` has."""
        self._check(False, "await app.get(...)")
        context = copy_context()
        context.run(self._get_ready)
        found = self.app.container.get(kind, label)
        return self.app._the_runner().run(found, context=context)

    def _check(self, looped: bool, instead: str) -> None:
        if (there := _in_a_loop()) is not looped:
            kind = "an async" if there else "a plain"
            raise RuntimeError(f"in {kind} test that is {instead}")

    def _get_ready(self, words: tuple[str, ...] = ()) -> None:
        if words or not self.app._is_ready:
            self.app._get_ready(words[: words.index("--")] if "--" in words else words)
        APP.set(self.app)  # so that it has what the test itself starts

    async def _call(self, words: tuple[str, ...], given: dict[str, Any]) -> Any:
        app, box = self.app, self.app.container

        async def what() -> Any:
            line = Arguments(words)
            # A flag of a setting may stand before the command's name.
            (await box.resolve(ConfigService)).take(line)
            box.values[Arguments] = line
            async with box.in_call():
                command = await box.get(Command, line.word())
                return await command(**given)

        try:
            with app._run.one():
                return await app._life(app._run, what)
        finally:
            # The app goes on here, where it stands still after ``app.run``. So what was
            # started answers, and isn't about to stop.
            app._run.told = False
            box.values.pop(Arguments, None)


class Testing:
    """Takes an ``App`` into the test, as the fixture ``testing`` says."""

    __test__ = False

    def __init__(
        self, theirs: Mapping[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._monkeypatch = monkeypatch
        self._tested: list[Tested] = []
        self._env: list[str] = []
        self._signals = {each: signal.getsignal(each) for each in SIGNALS}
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
        self._tested.append(tested := Tested(app, fakes or {}))
        if app.autoload:
            app.modules.load_all()
        for kind, fake in tested.fakes.items():
            app.container.provide(kind, fake)
        for name, value in settings.items():
            app.config[name] = value
        return tested

    @asynccontextmanager
    async def in_its_loop(self) -> AsyncIterator[None]:
        """Around an async test, in the loop and the task of that."""
        if not _in_a_loop():
            raise RuntimeError(
                "an app runs on asyncio alone, and this test on something else: have "
                'the fixture anyio_backend give "asyncio"'
            )
        errors: list[Exception] = []
        token = APP.set(APP.get())
        try:
            yield
        finally:
            for each in reversed(self._tested):
                with collected(errors):
                    await end(each.app, each.goes, each.fakes.values())
            APP.reset(token)
            _raise(errors)

    def end(self) -> None:
        errors: list[Exception] = []
        for each in reversed(self._tested):
            with collected(errors):
                end_now(each.app, each.fakes.values())
        if (setup := sys.modules.get("kubed.core.logs.setup")) is not None:
            setup.LOGS.undo()
        # An app that got one keeps them.
        for number, handler in self._signals.items():
            if signal.getsignal(number) is not handler:
                signal.signal(number, handler)
        _raise(errors)


def _raise(errors: list[Exception]) -> None:
    if len(errors) == 1:  # a group already, which names its app
        raise errors[0]
    if errors:
        raise ExceptionGroup("what was left of the apps didn't stop well", errors)


def _in_a_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True
