"""What answers one scheme of the URIs that stand for a value."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable


class Reference(ABC):
    """Gives what a URI stands for, such as ``op://vault/item``. Its label is the
    scheme. ``@reference`` makes one of a function, a method or a class."""

    each_time: bool = False  # as ``@reference`` has it

    @abstractmethod
    def __call__(self, uri: str) -> str | bytes | Awaitable[str | bytes]:
        """The text that is there, or its bytes in UTF-8. ``NotFound`` when nothing
        is."""
