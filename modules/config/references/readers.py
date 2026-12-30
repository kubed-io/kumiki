"""What reads ``env://`` and ``file://``, and why a read failed."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from pathlib import Path


class _ReadFailed(Exception):
    """A read that failed. ``args[0]`` is the reason, naming the reference's rest and
    never the text. ``missing`` says it found nothing, or blank text, which a
    reference that may be missing excuses (CFG-28)."""

    def __init__(self, reason: str, *, missing: bool = True) -> None:
        super().__init__(reason)
        self.missing = missing


def _env(environ: Mapping[str, str], name: str) -> Callable[[], str]:
    def read() -> str:
        text = environ.get(name)
        if text is None or not text.strip():  # blank is unset (CFG-10)
            raise _ReadFailed(f"no env var {name}")
        return text

    return read


class _File:
    """One file's reader: one stat on each read, and a read again when the file the
    path leads to, through any link, has another inode, size or mtime (CFG-27)."""

    def __init__(self, rest: str, cwd: Path) -> None:
        self._rest = rest
        self._path = Path(rest) if rest.startswith("/") else cwd / rest
        self._lock = threading.Lock()
        self._stamp: tuple[int, int, int] | None = None
        self._text = ""

    def __call__(self) -> str:
        with self._lock:
            try:
                return self._read()
            except _ReadFailed:
                self._stamp = None
                self._text = ""
                raise

    def _read(self) -> str:
        try:
            if self._stamp is not None and _stamp(self._path.stat()) == self._stamp:
                return self._text
            # The stamp is the opened file's, so it always matches the text read.
            with self._path.open("rb") as file:
                stamp = _stamp(os.fstat(file.fileno()))
                data = file.read()
        except (OSError, ValueError):  # ValueError: a NUL in the path
            raise _ReadFailed(f"no file {self._rest}") from None
        text = _text(data, self._rest)
        self._stamp, self._text = stamp, text
        return text


def _stamp(stat: os.stat_result) -> tuple[int, int, int]:
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _text(data: bytes, rest: str) -> str:
    """A file's bytes as its text, decoded and stripped, as CFG-26 checks it."""
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise _ReadFailed(f"no UTF-8 text in file {rest}") from None
    if not text:
        raise _ReadFailed(f"blank text in file {rest}")
    return text
