"""``file``: the reader of a setting that is what a file holds.

    body: dict = setting(default={}, read=file, arg="--file")

It is called with the name of the file when somebody asks for the setting. A dash is
standard input, as for most commands.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any, overload

from ..errors import Misconfigured, Missing

if TYPE_CHECKING:
    from ..serving.parsers import Parsers

_PARSERS: ContextVar[Callable[[], Parsers]] = ContextVar("kubed_core_parsers")


@contextmanager
def reads_with(parsers: Callable[[], Parsers]) -> Iterator[None]:
    """Has ``file`` read by these meanwhile. Whoever calls the reader of a setting says
    so, since a reader is one for all apps, and each app has formats of its own."""
    token = _PARSERS.set(parsers)
    try:
        yield
    finally:
        _PARSERS.reset(token)


class _Stdin:
    """Standard input, which is there once."""

    def __init__(self) -> None:
        self.stream: Any = None  # the one that was read, as a test has others
        self.whose = ""
        self.speaks: tuple[Any, str] | None = None

    def read(self, whose: str) -> str:
        stream = sys.stdin
        if self.speaks is not None and self.speaks[0] is stream:
            raise ValueError(
                f"a dash is standard input, and {self.speaks[1]} speaks on that: name "
                "a file"
            )
        if stream is None or stream.closed:
            raise ValueError("a dash is standard input, and there is none")
        if self.stream is stream:
            first = f"{self.whose} has it" if self.whose != whose else "it was read"
            raise ValueError(
                f"a dash is standard input, which is there once, and {first} already"
            )
        self.stream, self.whose = stream, whose
        return stream.read()

    def taken_by(self, who: str) -> None:
        """Says that ``who`` speaks on it from now on, so that no setting reads it. An
        error when one has read it."""
        if self.stream is sys.stdin and self.stream is not None:
            raise Misconfigured(
                f"{who} speaks on standard input, and the setting {self.whose} was "
                "read from there, by a dash: name a file for it"
            )
        self.speaks = sys.stdin, who

    def let_go(self) -> None:
        self.speaks = None


STDIN = _Stdin()


class File:
    """What ``file`` is, and what ``file(kind="text")`` gives."""

    def __init__(self, kind: str | None = None) -> None:
        self.kind = kind

    @overload
    def __call__(self, name: str, /) -> Any: ...
    @overload
    def __call__(self, /, *, kind: str) -> File: ...
    def __call__(self, name: str | None = None, /, *, kind: str | None = None) -> Any:
        """What is in the file ``name``, by what that ends with: JSON, YAML, TOML, or
        what else the app has a ``Parser`` for, and otherwise its text. A dash is
        standard input, read as YAML, which JSON is too. ``kind`` states another, or
        ``"text"``. For a setting that is a text it is always the text."""
        if name is None:
            return File(kind)
        kind, ends = kind or self.kind, Path(name).suffix.lower().lstrip(".")
        if name == "-":
            said, kind = "standard input", kind or "yaml"
            text = STDIN.read(getattr(name, "path", "a setting"))
        else:
            said, text = name, _text_of(name)
        if kind == "text" or not (kind or ends):
            return text
        parsers = _PARSERS.get(_of_the_core)()
        if kind is None and ends not in parsers.list():
            return text
        try:
            return parsers.parse(kind or ends, text)
        except Missing as error:
            raise ValueError(f"{said} can't be read: {error}") from None
        except ValueError as error:
            raise ValueError(f"{said} {str(error).removeprefix('it ')}") from None

    def for_a(self, kind: Any) -> File:
        """The same for a setting of the type ``kind``."""
        from kubed.config.plain.annotations import _members, _strip

        alone = _strip(kind)
        members = [_strip(each) for each in _members(alone) or (alone,)]
        texts = all(m is str or hasattr(m, "get_secret_value") for m in members)
        return File("text") if texts and self.kind is None else self

    def __repr__(self) -> str:
        return f"file(kind={self.kind!r})" if self.kind else "file"


def _text_of(name: str) -> str:
    try:
        return Path(name).read_bytes().decode()  # each end of a line as it is
    except OSError as error:
        raise ValueError(f"{name} can't be read: {error.strerror}") from None
    except UnicodeDecodeError:
        raise ValueError(f"{name} is no text in UTF-8") from None


def _of_the_core() -> Parsers:
    """Those for whoever reads with no app."""
    from .. import parsers  # noqa: F401 - which brings them
    from ..container import Container
    from ..serving.parsers import Parsers

    return Parsers(Container())


file = File()
