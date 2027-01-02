"""``Parsers``: reads a text in any format that somebody brings."""

from __future__ import annotations

import builtins
import re
from typing import Annotated, Any

from ..container.container import Container
from ..errors import Invalid, KubedError, Missing
from ..interfaces.parser import Parser
from ..registry.registry import provide
from ..registry.symbols import Label


class Unreadable(Invalid, ValueError):
    """A text isn't in the format that it was read as. It says where, and never what is
    there. ``lineno`` and ``colno`` are None when the parser doesn't say."""

    def __init__(self, format: str, error: Exception) -> None:
        self.lineno, self.colno = _place(error)
        at = f": line {self.lineno}, column {self.colno}" if self.lineno else ""
        super().__init__(f"it isn't {format.upper()}{at}")


@provide
class Parsers:
    """The formats that there are, each a ``Parser``. Only one that is asked for is
    made.

        def read(parsers: Parsers, path: Path):
            return parsers.parse(path.suffix, path.read_text())
    """

    def __init__(self, container: Container) -> None:
        self._container = container

    def list(self) -> builtins.list[str]:
        """Each by name."""
        return sorted(self._container.names(Parser))

    def parse(self, format: str, text: str) -> Any:
        """What is in ``text``. The ``format`` is a name, or what a file ends with."""
        name = format.lower().lstrip(".")
        symbol = Annotated[Parser, Label(name)]
        if not self._container.meanings.has(symbol):
            why = self._container.meanings.changes.why(symbol)
            there = ", ".join(self.list()) or "nothing"
            raise Missing(f"nothing reads the format {name!r}{why}. There is {there}")
        parser = self._container._now(symbol, (), None)
        try:
            return parser.loads(text)
        except KubedError:  # as of a library that isn't there
            raise
        except Exception as error:  # noqa: BLE001 - what it says can quote the text
            raise Unreadable(name, error) from None


def _place(error: Any) -> tuple[int | None, int | None]:
    """The line and the column, from 1 on, as any of our parsers says them. Some say it
    in a sentence alone, of which only the numbers are taken."""
    if (mark := getattr(error, "problem_mark", None)) is not None:
        return mark.line + 1, mark.column + 1
    if isinstance(getattr(error, "lineno", None), int):
        return error.lineno, getattr(error, "colno", None) or 1
    found = re.search(r"\bline (\d+),? col(?:umn)? (\d+)", str(error))
    return (int(found[1]), int(found[2])) if found else (None, None)
