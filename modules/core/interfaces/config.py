"""The config of an app, as whoever needs something of it has it: ``app.config``."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, overload

from ..errors import Invalid, Missing, Miswired
from .setting import Setting

if not TYPE_CHECKING:
    from ..registry.symbols import THE_CONTAINER

T = TypeVar("T")


class NoSuchKey(Missing, AttributeError):
    """For ``app.config.nope``. ``hasattr`` goes by it."""


class ConfigService(Protocol):
    """The config of an app as one thing. What needs several settings, or one by a name
    that is only known then, needs this, and a main function has it as ``app.config``:

        @command
        async def check(config: ConfigService):
            port = config.get("server.port")

    ``config.server.port`` and ``config["server.port"]`` are the same, and
    ``config["server.port"] = 9000`` is ``set``. A setting that is called as a method is
    got by its path alone.

    The methods are tools: when one is called, and what an unknown name means, is for
    the app. By itself this reads nothing. Each setting has the default that the code
    gives it, and nothing is unknown. An app's own service extends this and writes what
    it has use for, which is ``get`` for most. A class that has all of it needn't extend
    this.

        @provide(symbol=ConfigService)
        class OneFile(ConfigService):
            def __init__(self): self.all = json.loads(Path("app.json").read_text())
            def get(self, path): return self.all[path]
    """

    if not TYPE_CHECKING:  # or a class that doesn't extend this had to have it too

        def __init__(self, container: THE_CONTAINER = None) -> None:
            """The container has the settings. A service with an ``__init__`` of its own
            hands it on for what it leaves to this: ``super().__init__(container)``."""
            vars(self)["_box"] = container

    @overload
    def get(self, path: type[T]) -> T: ...
    @overload
    def get(self, path: str) -> Any: ...
    def get(self, path: Any) -> Any:
        """The value at ``path``, such as ``server.port``. It waits for nothing. What is
        wrong elsewhere in the config is no matter for it."""
        from ..settings.there import get_now

        return get_now(_box(self, "get"), path)

    async def resolve(self, path: Any) -> Any:
        """The same for what may have to be waited for, such as a secret that is kept
        somewhere else. ``get`` gives it from then on."""
        if type(self).get is not ConfigService.get:
            return self.get(path)
        from ..settings.there import get_later

        return await get_later(_box(self, "resolve"), path)

    def parse_known(self) -> None:
        """Sorts out what is known by now of all that the app was given, so that less is
        ``unknown``. It checks no value. An app can do it again once it knows more."""

    def parse(self) -> None:
        """The same, and what is still unknown is an error."""
        self.parse_known()
        if unknown := self.unknown:
            raise Invalid(f"unknown: {unknown}")

    async def validate(self) -> None:
        """Resolves everything. All that is wrong comes in one error."""

    @property
    def unknown(self) -> Any:
        """What the app was given and nothing has taken so far. It is false when there
        is nothing, and as a text it says what there is, without a value."""
        return ()

    @property
    def file(self) -> str | None:
        """The name of the config file, if there is one. How it is found is the
        service's own."""
        return None

    def set(self, path: str, value: Any) -> None:
        """Has code say what is at ``path``, before anybody has got it."""
        raise Miswired(f"{_called(self)} takes no value from code: it has no set")

    def register(self, thing: Any) -> None:
        """One more setting, for this app alone: what ``setting(...)`` gives, or a class
        with ``@setting``."""
        from ..settings.declared import declared_of, of

        of(box := _box(self, "register")).register(box, declared_of(thing))

    def names(self) -> list[str]:
        """The settings that there are, each by the first name of its path."""
        box = vars(self).get("_box")
        return [] if box is None else box.names(Setting)

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of the config file."""
        return {}

    # -- what the framework calls ------------------------------------------------------

    def take(self, line: Any) -> None:
        """Only the framework calls this. Takes what is the config's own out of the
        ``Arguments`` of one run, such as the flag of a setting, which may stand
        anywhere. It is called again when a module may have brought more."""

    def inputs(self) -> Iterable[Any]:
        """Only the framework calls this, for ``--help``. Each ``Input`` that the config
        takes from any line, and those without a flag are the words of the app's own."""
        return ()

    def read(self, setting: Any, needs: Any) -> Any:
        """Only the framework calls this, once for each setting that somebody needs. It
        is the setting as the code describes it, and ``needs`` is what the constructors
        of its classes have injected. What this gives is the ``Setting``, or what gives
        it once it is awaited. With None, ``resolve`` is asked for the value."""
        return None

    # -- the short ways to write ``get`` and ``set`` -----------------------------------

    def __getattr__(self, name: str) -> Any:
        # As Python asks of any object, or as a method of it that has a name wrong:
        # to get that would be to call the same method again, for ever.
        if name.startswith("_") or sys._getframe(1).f_locals.get("self") is self:
            raise AttributeError(f"{_called(self)} has no attribute {name!r}")
        names = self.names()
        if names and name not in names:
            has = ", ".join(sorted(names))
            raise NoSuchKey(f"there is no setting {name!r}: it has {has}")
        try:
            return self.get(name)
        except LookupError as error:
            if names:
                raise
            raise NoSuchKey(f"there is no setting {name!r}") from error

    @overload
    def __getitem__(self, path: type[T]) -> T: ...
    @overload
    def __getitem__(self, path: str) -> Any: ...
    def __getitem__(self, path: Any) -> Any:
        return self.get(path)

    def __setitem__(self, path: str, value: Any) -> None:
        self.set(path, value)

    def __dir__(self) -> Iterable[str]:
        return sorted({*super().__dir__(), *self.names()})


def _box(service: Any, name: str) -> Any:
    if (box := vars(service).get("_box")) is None:
        called = _called(service)
        raise Miswired(
            f"{called} leaves {name} to ConfigService, which needs the container for "
            f"it: super().__init__(container) in the __init__ of {called}"
        )
    return box


def _called(service: Any) -> str:
    return type(service).__qualname__
