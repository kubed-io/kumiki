"""``ConfigService``: the whole config of an app as one thing, and ``app.config``."""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Literal

from ..container.container import Container
from ..errors import Missing
from ..registry.keys import REQUIRED, Declared, how_of
from ..registry.registry import provide
from ..registry.running import command
from ..registry.symbols import Label, Property

if TYPE_CHECKING:
    from ..app import App


@provide
class ConfigService:
    """The config of an app as one thing: each value as it is once the file, the env
    vars and the flags are read.

        @command
        async def check(config: ConfigService):
            server = await config.get("server")
            port = await config.get("server.port")

    Each top-level key is a ``Property`` in the container, and is got from there. So no
    other key is read for it, and it is the very thing that whoever needs that key has.
    """

    def __init__(self, container: Container) -> None:
        self._container = container

    def names(self) -> list[str]:
        """The top-level keys that there are. Reads none."""
        return self._container.names(Property)

    async def get(self, path: str) -> Any:
        """What is at ``path``: a top-level key, or what is in it at any level, as
        ``server.port``, ``stations.north.url`` or ``steps.0.command``."""
        name = path.partition(".")[0]
        return _in(await self._container.get(Property, name), path)

    def get_now(self, path: str) -> Any:
        """The same for code that isn't async. A key with a reference that has to be
        awaited, such as ``op://``, is an error here until somebody has got it."""
        symbol = Annotated[Property, Label(path.partition(".")[0])]
        self._container.meanings.keys.by_code.got(symbol)
        return _in(self._container._now(symbol, (), None), path)

    def set(self, path: str, value: Any) -> None:
        """Has code say what is at ``path``, over the file, the env vars and the flags:

            config.set("server.port", 9000)
            config.set("server", {"host": "example.com", "port": 9000})
            config.set("started_by", "cron")  # which nothing declares, so code alone

        It has to come before anybody has read that key, since whoever holds the old
        value would go on with it. It is checked now, and can't be a reference: for what
        is behind a URI that code knows there is ``References``. A mapping sets what it
        has of a key with keys in it. For any other key it is the whole value.
        """
        self._container.meanings.keys.by_code.set(self._container, path, value)

    def register(
        self,
        name: str,
        type: Any,
        default: Any = REQUIRED,
        *,
        doc: str | None = None,
        env: str | Literal[False] | None = None,
        arg: str | int | None = None,
        file: bool = True,
    ) -> None:
        """Declares a top-level key for this app alone, as ``key`` does for all at the
        top of a file. It has to come before anybody has read one of that name."""
        how = how_of(default, doc, env, arg, file)
        declared = Declared(name, type, how, sys._getframe(1))
        self._container.meanings.keys.by_code.register(self._container, declared)

    @command
    def schema(self) -> dict[str, Any]:
        """Prints the JSON Schema of the config file.

        It has every key of the app and of its modules. An editor checks the file by it
        when the file names it under $schema. No value is read for it, and nothing is
        opened.
        """
        return self._container.meanings.keys.schema()


def _in(value: Any, path: str) -> Any:
    at, *parts = path.split(".")
    for part in parts:
        there = _keys_in(value)
        if part not in there:
            has = ", ".join(there) or "no keys"
            raise Missing(f"there is no {part!r} in {at!r} of the config: it has {has}")
        value, at = there[part](), f"{at}.{part}"
    return value


def _keys_in(value: Any) -> dict[str, Any]:
    """What a path can go on with after ``value``, each with how to get it."""
    if isinstance(value, Mapping):
        return {str(each): lambda e=each: value[e] for each in value}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return {str(i): lambda i=i: value[i] for i in range(len(value))}
    cls = type(value)
    names = [*getattr(cls, "model_fields", ())]
    if dataclasses.is_dataclass(cls):
        names += [each.name for each in dataclasses.fields(cls)]
    # What a class works out of its keys, as `url` of a host and a port.
    for base in cls.__mro__ if names else ():
        its = vars(base).items()
        names += [n for n, a in its if isinstance(a, property) and n not in names]
    own = [n for n in names if not n.startswith(("_", "model_"))]
    return {name: lambda n=name: getattr(value, n) for name in own}


class NoSuchKey(Missing, AttributeError):
    """For ``app.config.nope``. ``hasattr`` goes by it."""


class AppConfig:
    """What ``app.config`` is: the app's ``ConfigService``, for a main function, which
    isn't async. ``app.config.server.port`` and ``app.config["server.port"]`` are the
    same, and ``app.config["server.port"] = 9000`` is ``ConfigService.set``."""

    __slots__ = ("_app",)

    def __init__(self, app: App) -> None:
        object.__setattr__(self, "_app", app)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):  # as Python asks of any object
            raise AttributeError(name)
        if name not in (names := dir(self)):
            has = ", ".join(names) or "none"
            raise NoSuchKey(f"there is no config key {name!r}: it has {has}")
        return self[name]

    def __getitem__(self, path: str) -> Any:
        return self._app._configured(path)

    def __setitem__(self, path: str, value: Any) -> None:
        self._app._the_config().set(path, value)

    def __setattr__(self, name: str, value: Any) -> None:
        # One level down it couldn't be written so, where the values are fixed.
        raise AttributeError(f'set it by its path: app.config["{name}"] = ...')

    def __dir__(self) -> list[str]:
        return sorted(self._app.container.names(Property))
