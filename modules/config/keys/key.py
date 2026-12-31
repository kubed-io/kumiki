"""``Key``: one top-level key of a config, which is read by itself."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

from ..errors.errors import ConfigError
from ..loading.one_key import _load_key
from ..references.resolver import Resolver
from ..schema.keys import _schema_of_keys
from ..sections.annotations import _is_switch, _model_typed
from ..sections.field import _UNSET, Field
from ..sections.items import _Item
from ..sections.section import _check_key
from ..sources.file import ConfigFile
from ..sources.source import Source
from .composed import _composed


class Flag(NamedTuple):
    """A flag that sets a part of a key, for whoever takes the flags from the line.

    ``kind`` says how it is written: ``"value"`` with one value after it, ``"switch"``
    alone, and ``"repeated"`` once for each value. ``path`` is what it sets, such as
    ``redis.url``, and ``doc`` that setting's description.
    """

    name: str
    kind: Literal["value", "switch", "repeated"]
    path: str
    doc: str | None


class Found(NamedTuple):
    """What reading a key gives: its checked value, and where each part came from.

    ``sources`` has one entry for each setting, by its path. A key of a plain type is
    one setting, and one of a model has one for each field, at any depth.
    """

    value: Any
    sources: Mapping[str, Source]


class Key:
    """One top-level key of a config: its name, its type, and what it is without a
    source.

    ``type`` is a model that forbids unknown keys, such as a ``Config``, or any type
    that pydantic checks: ``str``, ``list[str]``, ``dict[str, RedisConfig]``. A setting
    that states no name gets one from its place: ``description`` is ``DESCRIPTION`` and
    ``--description``, and ``url`` of ``redis`` is ``REDIS_URL`` and ``--redis-url``.
    ``env`` and ``arg`` state the names of a plain type. A model's fields state theirs
    with ``Field``.

    Declaring a key reads nothing.

    Raises:
        TypeError: The type can't be checked, or a model in it allows unknown keys;
            ``env`` or ``arg`` is given for a model; or a default name is one that the
            system sets, such as ``PATH``.
        ValueError: The name can't be a key, or two settings have one env var or flag.
    """

    def __init__(
        self,
        name: str,
        type: Any,
        default: Any = _UNSET,
        *,
        doc: str | None = None,
        env: str | None = None,
        arg: str | None = None,
    ) -> None:
        _check_key(name)
        model = _model_typed(type)
        if model is not None and not (env is None and arg is None):
            raise TypeError(
                f"{name}: env= and arg= are for a plain type; the fields of "
                f"{model.__qualname__} state their own, with Field"
            )
        given: dict[str, Any] = {"doc": doc, "env": env, "arg": arg}
        if default is not _UNSET:
            given.update(default=default, validate_default=True)
        elif model is not None:
            # An empty mapping, so an error names the field that is missing.
            given.update(default_factory=dict, validate_default=True)
        self.name = name
        self.type = type
        self.doc = doc
        self._field = (type, Field(**given))
        self._composition = _composed({name: self._field})

    def __repr__(self) -> str:
        return f"Key({self.name!r}, {self.type!r})"  # never the default

    @property
    def flags(self) -> tuple[Flag, ...]:
        """Every flag that sets a part of this key."""
        return tuple(
            Flag(item.arg, _flag_kind(item), item.path, item.info.description)
            for item in self._composition.items
            if item.arg is not None
        )

    def read(
        self,
        file: ConfigFile | Mapping[str, Any] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        flags: Mapping[str, str | bool | Sequence[str]] | None = None,
        resolver: Resolver | None = None,
    ) -> Found:
        """This key's value, from its default, the file, its env vars and its flags,
        each over the one before.

        ``file`` is a ``ConfigFile``, or what a file holds as a mapping. Nothing is
        checked of its other keys. ``environ`` is ``os.environ`` when it isn't given.

        ``flags`` has the text of each flag that was taken from the line, by its name. A
        switch may be a ``bool``, and a repeated flag is the list of its texts. One text
        for it is all of them as JSON, as in its env var. Other keys' flags may be
        there too.

        ``resolver`` reads the references, and by default knows ``env://`` and
        ``file://``. One that is handed in reads ``env://`` from its own ``environ``.

        Raises:
            ConfigError: The value is wrong or missing, or the file can't be read. It
                names each path and its source, and never a secret's value.
        """
        environ = os.environ if environ is None else environ
        if resolver is None:
            resolver = Resolver(environ, Path.cwd())
        loaded, layers, lines = _load_key(
            self._composition, self.name, file, environ, flags or {}, resolver
        )
        if loaded is None:
            raise ConfigError(
                f"the config key {self.name!r} did not load:\n" + "\n".join(lines)
            )
        return Found(getattr(loaded, self.name), MappingProxyType(layers))

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of this key's value. It reads no value."""
        whole = _schema_of_keys(self._composition)
        alone = whole["properties"][self.name]
        return {**alone, "$defs": whole["$defs"]} if "$defs" in whole else alone


def _flag_kind(item: _Item) -> Literal["value", "switch", "repeated"]:
    if item.takes == "array":
        return "repeated"
    return "switch" if _is_switch(item.info.annotation) else "value"


def keys_schema(keys: Iterable[Key]) -> dict[str, Any]:
    """The JSON Schema of a config file that holds ``keys``. It reads no value.

    Each setting has its ``env`` and ``arg``. None is required, as it may come from
    those, and one that takes a reference allows one.

    Raises:
        ValueError: Two of them have one name, or one env var or flag.
    """
    fields: dict[str, Any] = {}
    for key in keys:
        if key.name in fields:
            raise ValueError(f"The key {key.name!r} is given twice")
        fields[key.name] = key._field
    return _schema_of_keys(_composed(fields))
