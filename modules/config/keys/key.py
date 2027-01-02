"""``Key``: one top-level key of a config, which is read by itself."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel
from pydantic.errors import PydanticInvalidForJsonSchema

from ..errors.errors import ConfigError, _SectionError
from ..loading.by_code import _set_by_code
from ..loading.one_key import _load_key, _merge_key, _references_of
from ..plain.parts import Part
from ..references.held import Reference
from ..references.resolver import PREFIXES, Resolver
from ..schema.keys import _schema_of_keys
from ..sections.annotations import _model_typed
from ..sections.field import _UNSET, Field
from ..sections.section import _check_key
from ..sources.file import ConfigFile
from ..sources.layers import _Layer
from ..sources.source import Source
from .composed import _composed
from .parts import _parts_of


class Found(NamedTuple):
    """What reading a key gives: its checked value, and where each part came from.

    ``sources`` has one entry for each setting, by its path. A key of a plain type is
    one setting, and one of a model has one for each field, at any depth.
    """

    value: Any
    sources: Mapping[str, Source]


class Merged:
    """What the sources say of one key, each over the one before. No reference in it is
    read yet, and nothing is checked.

    For whoever has to wait for what a reference stands for: it finds the texts of
    ``references`` first, and then ``resolved`` takes them.
    """

    def __init__(
        self, key: Key, data: dict[str, Any], layers: Sequence[_Layer]
    ) -> None:
        self._key, self._data, self._layers = key, data, layers
        self.references: tuple[Reference, ...] = tuple(
            _references_of(key._composition, data)
        )

    def __repr__(self) -> str:
        return f"Merged({self._key.name!r})"  # never the values

    def resolved(self, resolver: Resolver) -> Found:
        """The key's checked value, with each reference read by ``resolver``.

        Raises:
            ConfigError: As ``Key.read`` does.
        """
        key = self._key
        loaded, sources, lines = _load_key(
            key._composition, self._data, self._layers, resolver
        )
        if loaded is None:
            raise key._refused(lines)
        return Found(getattr(loaded, key._attr), MappingProxyType(sources))


class Key:
    """One top-level key of a config: its name, its type, and what it is without a
    source.

    ``type`` is a model that forbids unknown keys, such as a ``Config``, or any type
    that pydantic checks: ``str``, ``list[str]``, ``dict[str, RedisConfig]``. A setting
    that states no name gets one from its place: ``description`` is ``DESCRIPTION`` and
    ``--description``, and ``url`` of ``redis`` is ``REDIS_URL`` and ``--redis-url``.
    ``env`` and ``arg`` state the names of a plain type. A model's fields state theirs
    with ``Field``. ``arg=1`` is the first word of the line in place of a flag, and
    ``env=False``, ``arg=False`` and ``file=False`` say that it has none of that.
    ``marks`` stand beside the type, as in an ``Annotated``, and whatever else a
    ``Field`` takes, such as a limit, can be given too.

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
        env: str | Literal[False] | None = None,
        arg: str | int | None = None,
        file: bool = True,
        marks: Sequence[Any] = (),
        **field: Any,
    ) -> None:
        _check_key(name, any_name=True)
        model = _model_typed(type)
        if model is not None and not (env is None and arg is None):
            raise TypeError(
                f"{name}: env= and arg= are for a plain type; the fields of "
                f"{model.__qualname__} state their own, with Field"
            )
        given: dict[str, Any] = {"doc": doc, "env": env, "arg": arg, "file": file}
        given |= field
        if default is not _UNSET:
            given = {"default": default, "validate_default": True, **given}
        elif model is not None:
            # An empty mapping, so an error names the field that is missing.
            given.update(default_factory=dict, validate_default=True)
        self.name = name
        self.type = type
        self.doc = doc
        # A name that pydantic has a method of is written under it, and called another.
        self._attr = f"its_{name}" if hasattr(BaseModel, name) else name
        if self._attr != name:
            given["validation_alias"] = name
        its: Any = Annotated[(type, *marks)] if marks else type
        self._field = (its, Field(**given))
        self._composition = _composed({self._attr: self._field})

    def __repr__(self) -> str:
        return f"Key({self.name!r}, {self.type!r})"  # never the default

    @property
    def file(self) -> bool:
        """Whether the config file can set it."""
        return "file" not in self._composition.items[0].off

    @property
    def parts(self) -> tuple[Part, ...]:
        """Every part of this key that an env var, a flag or a word sets. It reads no
        value."""
        return _parts_of(self._composition.items)

    def read(
        self,
        file: ConfigFile | Mapping[str, Any] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        flags: Mapping[str | int, str | bool | Sequence[str]] | None = None,
        resolver: Resolver | None = None,
        code: Mapping[tuple[str, ...], Any] | None = None,
    ) -> Found:
        """This key's value, from its default, the file, its env vars, its words and
        flags, and what code sets, each over the one before.

        ``file`` is a ``ConfigFile``, or what a file holds as a mapping. Nothing is
        checked of its other keys. ``environ`` is ``os.environ`` when it isn't given.

        ``flags`` has the text of each flag that was taken from the line, by its name. A
        switch may be a ``bool``, and a repeated flag is the list of its texts. One text
        for it is all of them as JSON, as in its env var. Other keys' flags may be
        there too. A word is under its number. ``code`` is what code sets, by its path.

        ``resolver`` reads the references, and by default knows ``env://`` and
        ``file://``. One that is handed in reads ``env://`` from its own ``environ``.

        Raises:
            ConfigError: The value is wrong or missing, or the file can't be read. It
                names each path and its source, and never a secret's value.
        """
        environ = os.environ if environ is None else environ
        if resolver is None:
            resolver = Resolver(environ, Path.cwd())
        merged = self._merged(file, environ, flags, resolver.prefixes, code)
        return merged.resolved(resolver)

    def set_by_code(
        self,
        path: Sequence[str],
        value: Any,
        *,
        schemes: Iterable[str] = (),
        alone: bool = False,
    ) -> dict[tuple[str, ...], tuple[Any, Any]]:
        """What ``value`` sets at ``path``, which is below this key, or empty for all of
        it: each setting by its path, as it was given, which is for ``merged``, and as
        its type has it.

        A mapping sets what it has of a model's settings, and a model all of them. Any
        other is the setting's whole value, whatever other sources have. ``schemes`` and
        ``alone`` are as ``merged`` has them.

        Raises:
            ConfigError: It isn't of the setting's type, there is no such setting, or a
                reference is in it.
        """
        found, lines = _set_by_code(
            self._composition, (self.name, *path), value, _prefixes(schemes, alone)
        )
        if lines:
            raise self._refused(lines)
        return {loc[1:]: each for loc, each in found.items()}

    def merged(
        self,
        file: ConfigFile | Mapping[str, Any] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        flags: Mapping[str | int, str | bool | Sequence[str]] | None = None,
        schemes: Iterable[str] = (),
        alone: bool = False,
        code: Mapping[tuple[str, ...], Any] | None = None,
    ) -> Merged:
        """The first half of ``read``, up to its references, with the same sources.

        ``schemes`` are those that the caller answers beside ``env`` and ``file``, as
        the ``Resolver`` for the second half has them: in a setting that can hold other
        text too, only a scheme that is known makes a reference. With ``alone`` there
        are no others, and so not those two by themselves.

        Raises:
            ConfigError: A source can't be read, or has what its setting can't take.
        """
        environ = os.environ if environ is None else environ
        return self._merged(file, environ, flags, _prefixes(schemes, alone), code)

    def _merged(
        self,
        file: ConfigFile | Mapping[str, Any] | None,
        environ: Mapping[str, str],
        flags: Mapping[str | int, str | bool | Sequence[str]] | None,
        prefixes: tuple[str, ...],
        code: Mapping[tuple[str, ...], Any] | None,
    ) -> Merged:
        sets = {(self.name, *at): each for at, each in (code or {}).items()}
        data, layers, lines = _merge_key(
            self._composition, self.name, file, environ, flags or {}, prefixes, sets
        )
        if lines:
            raise self._refused(lines)
        return Merged(self, data, layers)

    def _refused(self, lines: Iterable[str]) -> ConfigError:
        said = "\n".join(lines)
        return ConfigError(f"the setting {self.name!r} did not load:\n{said}")

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of this key's value. It reads no value."""
        whole = _schema_of_keys(self._composition)
        alone = whole["properties"][self.name]
        return {**alone, "$defs": whole["$defs"]} if "$defs" in whole else alone


def _prefixes(schemes: Iterable[str], alone: bool) -> tuple[str, ...]:
    return (*(() if alone else PREFIXES), *(f"{each}://" for each in schemes))


def keys_schema(keys: Iterable[Key]) -> dict[str, Any]:
    """The JSON Schema of a config file that holds ``keys``. It reads no value.

    Each setting has its ``env`` and ``arg``. None is required, as it may come from
    those, and one that takes a reference allows one.

    Raises:
        TypeError: The type of one can't be written as JSON Schema, as a callable can't.
        ValueError: Two of them have one name, or one env var or flag.
    """
    keys, fields = list(keys), {}
    for key in keys:
        if key._attr in fields:
            raise ValueError(f"The key {key.name!r} is given twice")
        fields[key._attr] = key._field
    try:
        return _schema_of_keys(_composed(fields))
    except PydanticInvalidForJsonSchema:
        wrong = ", ".join(key.name for key in keys if not _has_schema(key))
        raise _SectionError(f"{wrong}: its type has no JSON Schema") from None


def _has_schema(key: Key) -> bool:
    try:
        key.schema()
    except PydanticInvalidForJsonSchema:
        return False
    return True
