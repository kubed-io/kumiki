"""Reading the config file, which is YAML unless somebody reads it in another way."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from ..errors.errors import ConfigError
from ..sections.annotations import _model_typed
from ..sections.keys import _accepts
from .layers import _blank, _drop, _Layer
from .source import Source

# OAS-13: a file names its schema for an editor; the loader skips it.
_SCHEMA_KEY = "$schema"


def _unblank(data: Mapping[str, Any]) -> dict[str, Any]:
    """A file's mapping without its blank entries, at every depth of nested mappings.

    A list and what it holds are left to the validators.
    """
    return {
        key: _unblank(value) if isinstance(value, Mapping) else value
        for key, value in data.items()
        if not _blank(value)
    }


Parse = Callable[[str, str], Any]  # takes a format, such as "yaml", and a text


def _as_yaml(format: str, text: str) -> Any:
    return yaml.safe_load(text)


def _parse_file(
    path: str, parse: Parse = _as_yaml
) -> tuple[dict[Any, Any], str | None]:
    """What the file at ``path`` holds, or the one line saying why it can't be read.

    The path is used as given. The line names the path and the trouble, never the
    file's text nor the parser's message, which quotes it. Only a ``ConfigError`` of
    ``parse`` is said as it is.
    """
    file = Path(path)
    data: Any = None
    text: str | None = None
    trouble: str | None = None
    try:
        if not file.exists():
            trouble = "does not exist"
        elif not file.is_file():
            trouble = "is not a file"
        else:
            text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        trouble = f"cannot be read: {type(exc).__name__}"
    if text is not None:
        try:
            data = parse(format := file.suffix.lstrip(".").lower() or "yaml", text)
        except ConfigError as exc:
            trouble = f"can't be read: {exc}"
        # Whatever the loader raises: a constructor's ValueError, such as a bad date,
        # quotes the value, and a bad tag's value can end in an AttributeError.
        except Exception as exc:  # noqa: BLE001  # CFG-9: never the exception's text
            mark = getattr(exc, "problem_mark", None)
            line = mark.line + 1 if mark else getattr(exc, "lineno", None)
            column = mark.column + 1 if mark else getattr(exc, "colno", None)
            written = "YAML" if parse is _as_yaml or format == "yml" else format.upper()
            trouble = f"is not valid {written}"
            if line is not None:
                trouble += f" at line {line}, column {column}"
    if trouble is None:
        if data is None:
            data = {}
        if not isinstance(data, dict):
            trouble = f"must be a mapping, not a {type(data).__name__}"
    if trouble is not None:
        return {}, f"  config file {path} {trouble}"
    return data, None


def _read_file(path: str) -> tuple[_Layer | None, str | None]:
    """The file layer read from ``path``, or the one line saying why it can't be."""
    data, trouble = _parse_file(path)
    if trouble is not None:
        return None, trouble
    try:
        data = _unblank(data)
    except RecursionError:  # an anchor whose mapping holds itself
        return None, f"  config file {path} is not valid YAML"
    data.pop(_SCHEMA_KEY, None)
    return _Layer("file", data, (((), path),)), None


class ConfigFile:
    """A config file. It is read when the first key is, and only once.

    A file that can't be read is an error for each key that is read from it. It is read
    as YAML, or by ``parse``, which is called with what its name ends with and its text.
    """

    def __init__(self, path: str | os.PathLike[str], parse: Parse = _as_yaml) -> None:
        self.path, self._parse = os.fspath(path), parse
        self._lock = threading.Lock()
        self._read: tuple[dict[Any, Any], str | None] | None = None

    def __repr__(self) -> str:
        return f"ConfigFile({self.path!r})"

    def _data(self) -> dict[Any, Any]:
        with self._lock:
            if self._read is None:
                self._read = _parse_file(self.path, self._parse)
        data, trouble = self._read
        if trouble is not None:
            raise ConfigError("the config did not load:\n" + trouble)
        return data


def _file_data(file: ConfigFile | Mapping[str, Any] | None) -> Mapping[Any, Any]:
    """What a file holds: one to be read, one already read, or none."""
    if file is None:
        return {}
    if isinstance(file, ConfigFile):
        return file._data()
    if isinstance(file, Mapping):
        return file
    raise TypeError(
        "file= takes a ConfigFile, or the mapping that a file holds, got a "
        f"{type(file).__qualname__}"
    )


def _key_layer(
    key: str, file: ConfigFile | Mapping[str, Any] | None
) -> tuple[_Layer, str | None]:
    """The layer of one top-level key of a file, and the line saying what is wrong with
    it. Nothing is said of the file's other keys."""
    path = file.path if isinstance(file, ConfigFile) else None
    empty = _Layer("file", {}, (((), path),))
    value = _file_data(file).get(key)
    try:
        data = _unblank({key: value})
    except RecursionError:  # an anchor whose mapping holds itself
        return empty, f"  {key} ({Source('file', path)}): holds itself"
    return empty._replace(data=data), None


def _not_for_the_file(
    model: type[BaseModel], layer: _Layer
) -> tuple[_Layer, list[tuple[tuple[str, ...], str]]]:
    """A file's layer without what the file can't set, and for each of those its loc and
    the line that says so."""
    found = list(_closed(model, layer.data, ()))
    for loc in found:
        layer = layer._replace(data=_drop(layer.data, loc))
    source = Source("file", layer.names[0][1])
    return layer, [(loc, f"  {'.'.join(loc)} ({source}): {_CLOSED}") for loc in found]


_CLOSED = "the config file can't set it"


def _closed(
    model: type[BaseModel], data: Any, loc: tuple[str, ...]
) -> Iterable[tuple[str, ...]]:
    for name, info in model.model_fields.items():
        extra, inner = info.json_schema_extra, _model_typed(info.annotation)
        for key in _accepts(model, name, info):
            if not isinstance(data, Mapping) or key not in data:
                continue
            if isinstance(extra, dict) and extra.get("file") is False:
                yield (*loc, key)
            elif inner is not None:
                yield from _closed(inner, data[key], (*loc, key))


def unknown_keys(
    file: ConfigFile | Mapping[str, Any] | None, known: Iterable[str]
) -> tuple[str, ...]:
    """The top-level names of a file that aren't in ``known``, in the file's order.

    ``$schema`` is never one of them, as an editor reads it.

    Raises:
        ConfigError: The file can't be read.
    """
    names = {*known, _SCHEMA_KEY}
    return tuple(str(name) for name in _file_data(file) if name not in names)
