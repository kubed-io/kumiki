"""``record``: how a library keeps a thing of a type of its own, such as an endpoint.

A decorator of the library calls it with what it made of a function. The thing is in the
container under its type and a label, so plugins, layers, ``remove`` and ``move`` are
what they are for everything else. ``container.records`` lists them.
"""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Callable
from functools import cached_property
from typing import Annotated, Any

from . import registry
from .marks import Mark, bound, is_method, mark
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

    ``made`` can be a method. It counts for each class that has it and is in the
    container, and the thing is handed out with a function in its place, which needs
    the object as any function needs a thing. So whoever fills the needs of functions
    has nothing to do for it. ``thing`` is a dataclass then, with ``made`` in a field.
    """
    kind = name_of(type(thing))
    if not hasattr(made, "__qualname__"):
        raise TypeError(f"{kind} is made of a function or a class, and not {made!r}")
    if is_method(made):
        fields = dataclasses.fields(thing) if dataclasses.is_dataclass(thing) else ()
        if not any(getattr(thing, each.name) is made for each in fields):
            raise TypeError(
                f"{place_of(made)} is a method, and {kind} is no dataclass that has it "
                "in a field"
            )
        record_method(type(thing), label, lambda cls, name: (thing, label), made)
        return
    registry.CLASSIFIERS.append(_Record(thing, label, made))


def record_method(
    kind: type,
    label: str | None,
    one: Callable[[type, str], tuple[Any, str]],
    made: Any,
) -> None:
    """``record`` for a method: ``one(cls, name)`` gives the thing and its label."""

    def make(cls: type, name: str, symbol: Any) -> registry.Classifier:
        return _OfMethod(*one(cls, name), made, cls, name, symbol)

    mark(made, Mark(kind, label, make))


def place_in(cls: type, name: str, symbol: Any) -> str:
    """The method ``name`` of what ``symbol`` stands for, for a message."""
    method = getattr(cls, name)
    inherited = name_of(method) != f"{name_of(cls)}.{name}"
    of = f" of {name_of(symbol)}" if inherited or symbol is not cls else ""
    return place_of(method) + of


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


class _OfMethod(_Record):
    def __init__(
        self, thing: Any, label: str, made: Any, cls: type, name: str, symbol: Any
    ) -> None:
        super().__init__(thing, label, getattr(cls, name))
        self._of = cls, name, symbol
        self._give = _GivenBound(thing, made, self._of)

    @property
    def place(self) -> str:
        return place_in(*self._of)


class _GivenBound(Given):
    """Gives ``thing`` with a function that needs the object where the method was."""

    def __init__(self, thing: Any, made: Any, of: tuple[type, str, Any]) -> None:
        self._thing, self._method, self._of = thing, made, of
        cls, name, _ = of
        self.__wrapped__ = getattr(cls, name)
        self.__module__, self.__qualname__ = (
            cls.__module__,
            f"{cls.__qualname__}.{name}",
        )

    @cached_property
    def thing(self) -> Any:  # type: ignore[override]
        function = bound(*self._of)
        fields = [each.name for each in dataclasses.fields(self._thing)]
        mine = [n for n in fields if getattr(self._thing, n) is self._method]
        return dataclasses.replace(self._thing, **dict.fromkeys(mine, function))
