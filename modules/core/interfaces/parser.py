"""What reads one format of a text, and writes it."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..errors import Invalid
from ..waiting import never_awaited_in


class Parser(ABC):
    """Reads a format, such as JSON. ``@parser`` says by which names it is asked for,
    which for a file is what its name ends with:

        @parser("xml")
        class Xml(Parser):
            def loads(self, text):
                return {each.tag: each.text for each in ElementTree.fromstring(text)}

    Nobody waits for what it does, so none of it is async.
    """

    def __init_subclass__(cls, **given: Any) -> None:
        super().__init_subclass__(**given)
        never_awaited_in(cls, "loads", "dumps")

    @abstractmethod
    def loads(self, text: str) -> Any:
        """What is in ``text``. Whatever it raises is a text that can't be read."""

    def dumps(self, data: Any) -> str:
        """``data`` as a text. One that only reads leaves this out."""
        raise Invalid(f"{type(self).__qualname__} only reads, and can't write")
