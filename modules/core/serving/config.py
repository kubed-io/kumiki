"""``ConfigService``: the whole config of an app as one thing, and ``app.config``."""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypeVar, overload

from ..container.container import Container
from ..errors import Misconfigured, Missing, SetupError
from ..registry.registry import provide
from ..registry.running import command
from ..settings.declared import registered, symbol
from ..settings.definition import UNSAID
from ..settings.fields import is_setting_class, names_in
from ..settings.held import Setting, value_of

if TYPE_CHECKING:
    from typing_extensions import Unpack

    from ..app import App
    from ..container.unknown import Unknown
    from ..settings.definition import How

T = TypeVar("T")


@provide
class ConfigService:
    """The config of an app as one thing: the value of each setting, as it is once the
    file, the env vars and the flags are read.

        @command
        async def check(config: ConfigService):
            server = await config.get("server")
            port = await config.get("server.port")

    Each is a ``Setting`` in the container, and is got from there. So no other is read
    for it, and it is the very thing that whoever needs that one has.
    """

    def __init__(self, container: Container) -> None:
        self._container = container

    def names(self) -> list[str]:
        """The top-level settings that there are. Reads none."""
        return self._container.names(Setting)

    @overload
    async def get(self, path: type[T]) -> T: ...
    @overload
    async def get(self, path: str) -> Any: ...
    async def get(self, path: Any) -> Any:
        """The value at ``path``: that of a setting, or what is in it at any level, as
        ``server.port``, ``stations.north.url`` or ``steps.0.command``. A class of
        settings, or what ``setting(...)`` gave, stands for its path."""
        if not isinstance(path, str):
            return await self._container.get(path)
        found = await self._container.get(Setting, path.partition(".")[0])
        return _in(found.value, path)

    def get_now(self, path: Any) -> Any:
        """The same for code that isn't async. A setting with a reference that has to be
        awaited, such as ``op://``, is an error here until somebody has got it."""
        if not isinstance(path, str):
            return self._container._now(path, (), None)
        asked = symbol(path.partition(".")[0])
        self._container.meanings.settings.by_code.got(asked)
        return _in(self._container._now(asked, (), None).value, path)

    def set(self, path: str, value: Any) -> None:
        """Has code say what is at ``path``, over the file, the env vars and the flags:

            config.set("server.port", 9000)
            config.set("server", {"host": "example.com", "port": 9000})
            config.set("started_by", "cron")  # which nothing declares, so code alone

        It has to come before anybody has read that setting, since whoever holds the old
        value would go on with it. It is checked now, and can't be a reference: for what
        is behind a URI that code knows there is ``References``. A mapping sets what it
        has of a class of settings. For any other setting it is the whole value.
        """
        self._container.meanings.settings.by_code.set(self._container, path, value)

    def register(
        self,
        name: str,
        type: Any = UNSAID,
        default: Any = UNSAID,
        **how: Unpack[How],
    ) -> None:
        """Declares a setting for this app alone, as ``setting`` does for all at the top
        of a file: ``config.register("region", str, "north")``, or the name and a class
        with ``@setting``. It has to come before anybody has read one of that name."""
        declared = registered(name, type, default, dict(how), sys._getframe(1))
        self._container.meanings.settings.by_code.register(self._container, declared)

    @command
    def schema(self) -> dict[str, Any]:
        """Prints the JSON Schema of the config file.

        It has every setting of the app and of its modules. An editor checks the file by
        it when the file names it under $schema. No value is read for it, and nothing is
        opened.
        """
        return self._container.meanings.settings.schema()

    @command
    async def validate(self) -> None:
        """Checks the whole config.

        Every setting is read for it, and so is standard input for one that is a dash.
        All that is wrong comes in one error. When nothing is, nothing is said.
        """
        # Once there are more settings, as after a module was loaded, it can be called
        # again: what was read stays as it is.
        wrong = []
        for name in self.names():
            try:
                await self._container.get(Setting, name)
            except SetupError as error:
                wrong.append(str(error))
        if wrong:
            raise Misconfigured("\n  ".join(dict.fromkeys(wrong)))

    @property
    def unknown(self) -> Unknown:
        """What the app was given and no setting takes, as of now: the rest of the line
        that it was started with, and names in the config file. Nothing is said of it
        anywhere, so what to make of it is for the app, and when:

            await config.validate()
            if config.unknown:
                log.warning("unknown: %s", config.unknown)
        """
        from ..container.unknown import unknown

        return unknown(self._container)


def _in(value: Any, path: str) -> Any:
    at, *parts = path.split(".")
    for part in parts:
        value = value_of(value)
        try:
            value = _step(value, part)
        except (LookupError, AttributeError, ValueError):
            has = ", ".join(_names_in(value)) or "nothing in it"
            raise Missing(
                f"there is no {part!r} in {at!r} of the config: it has {has}"
            ) from None
        at = f"{at}.{part}"
    return value


def _step(value: Any, part: str) -> Any:
    """What is called ``part`` in ``value``. An object is asked as Python asks it, and a
    mapping or a list by a key or a number."""
    if isinstance(value, Mapping):
        return next(each for key, each in value.items() if str(key) == part)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        if not part.isdecimal():
            raise LookupError(part)
        return value[int(part)]
    if part not in _names_in(value):
        raise LookupError(part)
    return getattr(value, part)


def _names_in(value: Any) -> list[str]:
    """What a path can go on with after ``value``."""
    if isinstance(value, Mapping):
        return list(map(str, value))
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [str(i) for i in range(len(value))]
    cls = type(value)
    if cls.__module__ == "builtins":
        return []
    names = names_in(cls) if is_setting_class(cls) else []
    own = [*getattr(cls, "model_fields", ()), *getattr(value, "__dict__", ())]
    # What a class works out of its settings, as `url` of a host and a port.
    for base in cls.__mro__[:-1]:
        own += [n for n, each in vars(base).items() if not callable(each)]
    hidden = ("_", "model_")
    return list(dict.fromkeys(n for n in (*names, *own) if not n.startswith(hidden)))


class NoSuchKey(Missing, AttributeError):
    """For ``app.config.nope``. ``hasattr`` goes by it."""


class AppConfig:
    """What ``app.config`` is: the app's ``ConfigService``, for a main function, which
    isn't async. ``app.config.server.port`` and ``app.config["server.port"]`` are the
    same, and ``app.config["server.port"] = 9000`` is ``ConfigService.set``. What is
    ``unknown`` is the service's too, and a setting of that name is got by its path."""

    __slots__ = ("_app",)

    def __init__(self, app: App) -> None:
        object.__setattr__(self, "_app", app)

    @property
    def unknown(self) -> Unknown:
        return self._app._the_config().unknown

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):  # as Python asks of any object
            raise AttributeError(name)
        if name not in (names := dir(self)):
            has = ", ".join(names) or "none"
            raise NoSuchKey(f"there is no setting {name!r}: it has {has}")
        return self[name]

    @overload
    def __getitem__(self, path: type[T]) -> T: ...
    @overload
    def __getitem__(self, path: str) -> Any: ...
    def __getitem__(self, path: Any) -> Any:
        return self._app._configured(path)

    def __setitem__(self, path: str, value: Any) -> None:
        self._app._the_config().set(path, value)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f'set it by its path: app.config["{name}"] = ...')

    def __dir__(self) -> list[str]:
        return sorted(self._app.container.names(Setting))
