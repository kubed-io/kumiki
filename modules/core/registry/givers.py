"""What gives things in another form than they are registered in: the methods of a class
as commands, or a setting as the class that it is.

A library that has such things adds a class of its own to ``GIVERS``, and each container
makes one of each. So the container has one way for all of them, and knows none.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .symbols import type_of

if TYPE_CHECKING:
    from ..container.meanings import Meanings
    from .registry import Classifier


class Giver:
    """Each method is for what this one has, and leaves anything else as it is.

    A type that it ``owns`` is given by nobody else: one that isn't there is an error
    for whoever needs it, and is never built by itself or left out.
    """

    kind: Any = None  # the type that what it owns goes by, as Setting

    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings

    def changed(self) -> None:
        """Something was registered since, or taken away."""

    def of(self, bare: Any, found: list[Classifier]) -> list[Classifier]:
        """What it gives of the type ``bare``, beside what is registered, ``found``."""
        return []

    @classmethod
    def owns(cls, bare: Any) -> bool:
        return False

    def itself(self, asked: Any) -> Any:
        """The symbol that ``asked`` stands for, when it is another way to ask for that.
        Whoever replaces it replaces that for everybody."""
        return asked

    def wraps(self, wrapped: Any, asked: Any) -> bool:
        """Whether who wraps ``wrapped`` wraps ``asked``."""
        return False

    def made(self, factory: Any, asked: Any, wraps: Any = None, base: Any = None):
        """What is called for ``asked`` in the place of ``factory``. That one wraps
        ``wraps``, when it does, over what ``base`` makes."""
        return factory

    def kept(self, asked: Any, value: Any, source: str = "code") -> Any:
        """``value`` as it is kept under ``asked``."""
        return value

    def check(self, annotation: Any, asker: Any) -> None:
        """An error when ``asker`` can't have what it asks for by ``annotation``. It is
        None for the app."""

    def why_not(self, kind: Any) -> str | None:
        """Why nothing gives a ``kind``, or why it isn't built as any class is."""
        return None

    def told(self, value: Any) -> Any:
        """``value`` as it is printed: as JSON has it, and with no secret in it."""
        return value


# Append-only. A container makes one of each, and looks for more as it goes.
GIVERS: list[type[Giver]] = []


def owner_of(symbol: Any) -> type[Giver] | None:
    """Who alone gives what ``symbol`` asks for, if it is such a thing."""
    bare = type_of(symbol)
    return next((each for each in GIVERS if each.owns(bare)), None)
