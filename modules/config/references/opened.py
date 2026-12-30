"""A ``file://`` read from one open file, judged by its real path (CON-10)."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from .readers import _ReadFailed, _text

try:
    import fcntl
except ImportError:  # Windows has none
    fcntl = None  # type: ignore[assignment]

# Read-only, and without waiting: a FIFO with no writer opens at once (CON-10). The
# rest keep the descriptor out of a child, a terminal from becoming the controlling
# one, and Windows from translating line ends. A flag a platform lacks is 0.
_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_BINARY", 0)
)


def _read_opened(
    rest: str, cwd: Path, judge: Callable[[str], None] | None = None
) -> str:
    """The text of the ``file://`` reference ``rest``, a path against ``cwd`` unless
    it starts with ``/``, read from one open file and never cached (CON-10). A file
    that isn't a regular one is refused before it is read, and ``judge``, when given,
    is called with ``file://`` and the open file's real path before it is read."""
    path = Path(rest) if rest.startswith("/") else cwd / rest
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except (OSError, ValueError):  # ValueError: a NUL in the path
        raise _ReadFailed(f"no file {rest}") from None
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise _ReadFailed("not a regular file", missing=False)
        if judge is not None:
            judge("file://" + _real_path(fd, path, opened))
        chunks: list[bytes] = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
    except OSError:
        raise _ReadFailed(f"no file {rest}") from None
    finally:
        os.close(fd)
    return _text(b"".join(chunks), rest)


def _real_path(fd: int, path: Path, opened: os.stat_result) -> str:
    """The real path of the open file ``fd``, as the file itself names it, or, where
    it can't, ``path`` resolved again and leading to the same file (CON-10). Never
    the path looked up again where the file can name itself: two swaps on the way
    would get past that."""
    changed = _ReadFailed("the file changed while it was opened", missing=False)
    try:
        real = os.readlink(f"/proc/self/fd/{fd}")  # noqa: PTH115 - the descriptor's link; the tests patch os.readlink
    except OSError:
        pass  # no /proc
    else:
        # An unlinked file's link ends in " (deleted)", which fails closed.
        if real.endswith(" (deleted)") or not real.startswith("/"):
            raise changed
        return real
    get_path = getattr(fcntl, "F_GETPATH", None)  # macOS
    if get_path is not None:
        try:
            named = fcntl.fcntl(fd, get_path, bytes(1024))
        except OSError:
            raise changed from None
        real = os.fsdecode(named.split(b"\0", 1)[0])
        if not real.startswith("/"):
            raise changed
        return real
    # Narrows the window between the open and the rule, and doesn't close it.
    try:
        real = os.path.realpath(path, strict=True)
        now = Path(real).stat()
    except OSError:
        raise changed from None
    if (now.st_dev, now.st_ino) != (opened.st_dev, opened.st_ino):
        raise changed
    return real
