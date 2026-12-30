"""Reading the YAML config file."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from .layers import _blank, _Layer


def _unblank(data: Mapping[str, Any]) -> dict[str, Any]:
    """A file's mapping without its blank entries, at every depth of nested mappings.

    A list and what it holds are left to the validators.
    """
    return {
        key: _unblank(value) if isinstance(value, Mapping) else value
        for key, value in data.items()
        if not _blank(value)
    }


def _read_file(path: str) -> tuple[_Layer | None, str | None]:
    """The file layer read from ``path``, or the one line saying why it can't be.

    The path is used as given. The line names the path and the trouble, never the
    file's text nor the parser's message, which quotes it.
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
            data = yaml.safe_load(text)
        # Whatever the loader raises: a constructor's ValueError, such as a bad date,
        # quotes the value, and a bad tag's value can end in an AttributeError.
        except Exception as exc:  # noqa: BLE001  # CFG-9: never the exception's text
            mark = getattr(exc, "problem_mark", None)
            trouble = "is not valid YAML"
            if mark is not None:
                trouble += f" at line {mark.line + 1}, column {mark.column + 1}"
    if trouble is None:
        if data is None:
            data = {}
        if not isinstance(data, dict):
            trouble = f"must be a mapping, not a {type(data).__name__}"
        else:
            try:
                data = _unblank(data)
            except RecursionError:  # an anchor whose mapping holds itself
                trouble = "is not valid YAML"
            else:
                # OAS-13: a file names its schema for an editor; the loader skips it.
                data.pop("$schema", None)
    if trouble is not None:
        return None, f"  config file {path} {trouble}"
    return _Layer("file", data, (((), path),)), None
