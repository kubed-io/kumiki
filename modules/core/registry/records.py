"""``record``: how a library keeps a thing of a type of its own, such as an endpoint.

A decorator of the library calls it with what it made of a function. The thing is in the
container under its type and a label, so plugins, layers, ``remove`` and ``move`` are
what they are for everything else. ``container.records`` lists them.
"""

from __future__ import annotations

import inspect
from typing import Annotated, Any

from . import registry
from .symbols import TRANSIENT, Label, name_of, place_of, symbol_of


def record(thing: object, label: str, made: Any) -> None:
    """Registers ``thing`` as it is, under its own type and ``label``, with every
    container. ``made`` is the function or the class that it was made of, which says
    whose it is and where it was written.

        def tool(function):
            record(Tool(function.__name__, function), function.__name__, function)
            return function

    What is for one container alone goes in with
    ``container.provide(Annotated[Tool, Label(name)], Tool(...))``.
    """
    kind = name_of(type(thing))
    if not hasattr(made, "__qualname__"):
        raise TypeError(f"{kind} is made of a function or a class, and not {made!r}")
    outer = made.__qualname__.rpartition(".")[0]
    if outer and not outer.endswith("<locals>") and not inspect.isclass(made):
        raise TypeError(
            f"{place_of(made)} is a method, and {kind} is made of a function: what it "
            "works on is a parameter of it"
        )
    registry.CLASSIFIERS.append(_Record(thing, label, made))


class Given:
    """Gives ``thing``. It is from where ``made`` is, and needs nothing."""

    __signature__ = inspect.Signature()

    def __init__(self, thing: object, made: Any) -> None:
        self.thing = thing
        self.__wrapped__ = made  # for the place in a message
        self.__module__, self.__qualname__ = made.__module__, made.__qualname__
        self.__firstlineno__ = getattr(made, "__firstlineno__", None)

    def __call__(self) -> Any:
        return self.thing


class _Record(registry.Classifier):
    stands_for = False

    def __init__(self, thing: object, label: str, made: Any) -> None:
        super().__init__(made, Annotated[type(thing), Label(label)], TRANSIENT)
        self._give = Given(thing, made)

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self._give
