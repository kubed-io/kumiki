"""The schemes that the core answers: ``env://`` and ``file://``. An app removes, moves
and replaces them as anything else."""

from __future__ import annotations

import os
from pathlib import Path

from ..errors import NotFound
from ..logs.urls import _userinfo_masked
from ..registry.references import reference


@reference("env", each_time=True)
def env(uri: str) -> str:
    name = uri.partition("://")[2]
    if not (found := os.environ.get(name, "")).strip():
        raise NotFound(f"no env var {_userinfo_masked(name)}")
    return found


@reference("file", each_time=True)
class File:
    def __init__(self) -> None:
        self._folder = Path.cwd()  # a process can leave it, as a daemon does

    def __call__(self, uri: str) -> str:
        path = uri.partition("://")[2]
        shown = _userinfo_masked(path)
        try:
            found = (self._folder / path).read_bytes().decode().strip()
        except UnicodeDecodeError:
            raise NotFound(f"no UTF-8 text in file {shown}") from None
        except (OSError, ValueError):  # a NUL in the path
            raise NotFound(f"no file {shown}") from None
        if not found:
            raise NotFound(f"blank text in file {shown}")
        return found
