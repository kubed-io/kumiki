"""``key`` and ``@config``: what declares a top-level key of the config.

A key is a thing in the container like any other. It is of the type ``Property``, and
its name is the label, so layers, modules, ``remove`` and ``move`` are what they are for
everything else. It is read when it is first asked for. ``kubed.config`` does that, and
is only imported once a key is declared.
"""

from __future__ import annotations

import logging
import os
import sys
import typing
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeVar

from ..errors import Misconfigured
from . import registry
from .inputs import Arguments
from .references import OWN, Reference, References
from .symbols import (
    SINGLETON,
    Label,
    Property,
    Recipe,
    is_union,
    type_of,
)

if TYPE_CHECKING:
    from kubed.config import Key

    from ..container import Container as THE_CONTAINER
else:
    from .registry import THE_CONTAINER

C = TypeVar("C", bound=type)

log = logging.getLogger("kubed.core")

CONFIG_FILE = "CONFIG_FILE"  # names the config file, and so does this flag
CONFIG_FLAG = "--config-file"

REQUIRED: Any = object()


def key(
    name: str,
    type: Any,
    default: Any = REQUIRED,
    *,
    doc: str | None = None,
    env: str | Literal[False] | None = None,
    arg: str | int | None = None,
    file: bool = True,
) -> None:
    """Declares one top-level key of the config: ``key("description", str, "none yet")``
    is set by ``description:`` in the config file, by ``DESCRIPTION`` and by
    ``--description``, each over the one before. ``env`` and ``arg`` state other names.

    ``arg=1`` is the first word that the app is started with, in place of a flag.
    ``env=False``, ``arg=False`` and ``file=False`` say that it can't be set there. With
    all three, code sets it: ``config.set("description", ...)``.

    Whatever needs it has a parameter of that name, ``description: Property[str]``. It
    is read then, and nothing is read here. Without a ``default`` it has to be given.
    """
    _record(name, type, how_of(default, doc, env, arg, file), "key")


def how_of(default: Any, doc: Any, env: Any, arg: Any, file: bool) -> dict[str, Any]:
    """What a ``Key`` is made with beside its name and its type."""
    how = {"doc": doc, "env": env, "arg": arg, "file": file}
    return how if default is REQUIRED else {"default": default, **how}


def config(name: str) -> Callable[[C], C]:
    """Declares a top-level key with keys in it, out of a class that extends ``Config``:
    ``url`` of ``@config("redis")`` is ``redis: {url: ...}`` in the config file,
    ``REDIS_URL`` and ``--redis-url``. A ``Field`` states other names."""
    if not isinstance(name, str):
        raise TypeError('@config needs the name of its key: @config("redis")')

    def record(cls: C) -> C:
        from kubed.config import config as marked

        marked(name)(cls)
        _record(name, cls, {}, "@config")
        return cls

    return record


def _record(name: str, type: Any, how: dict[str, Any], said: str) -> None:
    caller = sys._getframe(2)
    check_the_top(caller, said, name)
    declared = Declared(name, type, how, caller)
    registry.CLASSIFIERS.append(declared)


def check_the_top(caller: Any, said: str, name: str) -> None:
    if caller.f_code.co_name != "<module>":
        # It would stay for every app in the process, each time the function runs.
        raise TypeError(
            f"{said} is for the top of a file, and the config key {name!r} is "
            f"declared in {caller.f_code.co_name}. There it is config.register(...) of "
            "the ConfigService, for that app alone"
        )


class Declared(registry.Classifier):
    """A key as it was declared. Whoever wrote it is told at once what is wrong."""

    stands_for = False

    def __init__(self, name: str, type: Any, how: dict[str, Any], caller: Any) -> None:
        self.type, self.how = type, how
        self._named: dict[str, Key] = {}
        self.called(name)
        super().__init__(
            _Reading(self, name, caller), Annotated[Property, Label(name)], SINGLETON
        )

    def is_a(self, cls: Any) -> bool:
        """Whether what it gives is a ``cls``."""
        return self.type is cls

    def called(self, name: str) -> Key:
        """The key as it is under ``name``, which its env vars and flags follow from."""
        if name not in self._named:
            from kubed.config import Key

            made = Key(name, self.type, **self.how)
            for each in made.flags:
                if each.name in ("--help", "--version"):  # which every app has
                    raise ValueError(
                        f"{each.path}: the flag {each.name} is the app's own: state "
                        "another with arg="
                    )
            self._named[name] = made
        return self._named[name]


class _Reading:
    """What the container calls for a key. It is from where the key was declared."""

    def __init__(self, declared: Declared, name: str, caller: Any) -> None:
        self.declared = declared
        self.__module__ = caller.f_globals.get("__name__", "")
        self.__qualname__ = f"key({name!r})"
        self.__firstlineno__ = caller.f_lineno

    def __call__(self, container: THE_CONTAINER, file: KeyFile) -> Any:
        """The value, or what gives it once it is awaited: when something in it is a
        reference that somebody in the container answers."""
        keys, line = container.meanings.keys, container.values.get(Arguments)
        with in_a_line():
            own = keys.named(self.declared)
            keys.check_names(own)
            schemes = container.names(Reference)
            texts = keys.texts_of(own)
            for each in own.flags:
                keys.read_with.pop(each.name, None)
                if each.name in texts:
                    keys.read_with[each.name] = texts[each.name]
            merged = own.merged(
                file.file,
                flags=texts,
                schemes=schemes,
                code=keys.by_code.given(self.declared),
            )
        theirs = [each for each in merged.references if each.scheme not in OWN]

        def value(read: Callable[[str], str]) -> Any:
            from kubed.config import Resolver

            # A scheme that was moved is still answered, and isn't listed.
            known = dict.fromkeys([*schemes, *(each.scheme for each in theirs)], read)
            with in_a_line():
                found = merged.resolved(Resolver(os.environ, Path.cwd(), known))
            if (masks := sys.modules.get("kubed.core.logs.masks")) is not None:
                masks.keep(found.value)
            if line is None or line.running:
                keys.warn(file)
            return found.value

        async def found() -> Any:
            references = await container.resolve(References, (), self)
            await references.find(theirs)
            return value(references.last)

        return found() if theirs else value(str)  # which nothing calls


@contextmanager
def in_a_line() -> Iterator[None]:
    """What is wrong with a value, as an error for who runs the app."""
    from kubed.config import ConfigError

    try:
        yield
    except ConfigError as error:
        first, *wrong = str(error).splitlines()
        said = "; ".join(map(str.strip, wrong)) or first
        raise Misconfigured(said) from None


class KeyFile:
    """The config file, which is read once, or none."""

    def __init__(self, path: str | None) -> None:
        from kubed.config import ConfigFile

        self.file = ConfigFile(path) if path else None
        self._said = False

    def warn(
        self,
        known: Iterable[str],
        moved: Callable[[str], str],
        closed: Callable[[str], bool],
    ) -> None:
        """Says once which of its names are no key. A key that a module brings is known
        when that is loaded, so it is said when what loads any has had its turn. And
        which are ``closed`` to the file, which is as good as none."""
        from kubed.config import ConfigError, unknown_keys

        if self._said or self.file is None:
            return
        self._said = True
        with suppress(ConfigError):  # whoever asked for a key was told
            names = list(known)
            unknown = unknown_keys(self.file, names)
            there = unknown_keys(self.file, unknown)
            if shut := [each for each in there if closed(each)]:
                log.warning(
                    "%s has %s, which the config file can't set",
                    self.file.path,
                    ", ".join(map(repr, shut)),
                )
            if unknown:
                said = [
                    f"{each!r}" + (f" (it is {now!r} by now)" if now != each else "")
                    for each in unknown
                    for now in [moved(each)]
                ]
                log.warning(
                    "%s has %s, and there is no such config key. The keys are %s",
                    self.file.path,
                    ", ".join(said),
                    ", ".join(map(repr, names)),
                )


@registry.provide
def key_file(container: THE_CONTAINER) -> KeyFile:
    given = container.meanings.keys.text_of(CONFIG_FLAG) or ""
    container.meanings.keys.read_with[CONFIG_FLAG] = given or None
    path = given if str(given).strip() else os.environ.get(CONFIG_FILE, "")
    return KeyFile(path if path.strip() else None)


def declared_by(recipe: Recipe | None) -> Declared | None:
    """The key that ``recipe`` reads. None for what gives one in another way, such as
    code that set it."""
    return getattr(recipe.factory if recipe else None, "declared", None)


def fits(has: Any, wanted: Any) -> bool:
    """Whether what is of the type ``has`` can be handed to who wants a ``wanted``: the
    same type, or one below it. What can't be told is let be, as a protocol is."""
    has, wanted = _bare(has), _bare(wanted)
    if has == wanted or wanted in (Any, object) or isinstance(wanted, TypeVar):
        return True
    if is_union(has):
        return all(fits(each, wanted) for each in typing.get_args(has))
    if is_union(wanted):
        return any(fits(has, each) for each in typing.get_args(wanted))
    if typing.get_origin(has) is typing.Literal:
        given = typing.get_args(has)
        if typing.get_origin(wanted) is typing.Literal:
            return set(given) <= set(typing.get_args(wanted))
        return all(fits(type(each), wanted) for each in given)
    if typing.get_origin(wanted) is typing.Literal:
        return False
    if getattr(wanted, "_is_protocol", False):
        return True
    above, below = typing.get_origin(wanted) or wanted, typing.get_origin(has) or has
    try:
        if not issubclass(below, above):
            return False
    except TypeError:  # one of them is no class, as a name in quotes isn't
        return True
    parts, asked = typing.get_args(has), typing.get_args(wanted)
    return len(parts) != len(asked) or all(map(fits, parts, asked))


def _bare(kind: Any) -> Any:
    """The type under any ``Annotated``, ``NewType`` and alias around it."""
    while True:
        if hasattr(kind, "__metadata__"):
            kind = type_of(kind)
        elif hasattr(kind, "__supertype__"):
            kind = kind.__supertype__
        elif hasattr(kind, "__value__") and not isinstance(kind, type):
            kind = kind.__value__
        else:
            return type(None) if kind is None else kind
