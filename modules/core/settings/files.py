"""``file``: the reader of a setting that is what a file holds.

    body: dict = setting(default={}, read=file, arg="--file")

It is called with the name of the file when somebody asks for the setting. A dash is
standard input, as for most commands.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, overload

from ..errors import Misconfigured


def _yaml(text: str) -> Any:
    import yaml

    return yaml.safe_load(text)


def _toml(text: str) -> Any:
    import tomllib

    return tomllib.loads(text)


_KINDS: dict[str, Callable[[str], Any]] = {
    "json": json.loads,
    "yaml": _yaml,
    "toml": _toml,
    "text": str,
}
_ENDINGS = {".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml"}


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
        if kind is not None and kind not in _KINDS:
            raise ValueError(f"no kind of file is {kind!r}: it is {', '.join(_KINDS)}")
        self.kind = kind

    @overload
    def __call__(self, name: str, /) -> Any: ...
    @overload
    def __call__(self, /, *, kind: str) -> File: ...
    def __call__(self, name: str | None = None, /, *, kind: str | None = None) -> Any:
        """What is in the file ``name``, by what that ends with: JSON, YAML or TOML, and
        otherwise its text. A dash is standard input, read as YAML, which JSON is too.
        ``kind`` states another. For a setting that is a text it is always the text."""
        if name is None:
            return File(kind)
        kind = kind or self.kind or _ENDINGS.get(Path(name).suffix.lower())
        if name == "-":
            said, kind = "standard input", kind or "yaml"
            text = STDIN.read(getattr(name, "path", "a setting"))
        else:
            said, kind = name, kind or "text"
            text = _text_of(name)
        try:
            return _KINDS[kind](text)
        except Exception as error:  # noqa: BLE001 - what it says can quote the file
            raise ValueError(f"{said} isn't {kind.upper()}{_place(error)}") from None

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


def _place(error: Any) -> str:
    """Where it goes wrong, without what is there."""
    mark = getattr(error, "problem_mark", None)
    line = mark.line + 1 if mark else getattr(error, "lineno", None)
    column = mark.column + 1 if mark else getattr(error, "colno", None)
    return f": line {line}, column {column}" if line else ""


file = File()
