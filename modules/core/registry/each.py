"""``@each``: many of what something makes once.

A module has one function that makes its client, out of one setting. An app
that needs several has settings for each of them, by name. This says which settings
there are, and the module's own function makes each (``container/each.py``).
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterable, Mapping
from typing import Any, TypeVar

from ..errors import Miswired
from ..settings.held import Setting, value_of
from . import registry
from .hooks import check_called_once
from .symbols import label_of, name_of, symbol_of

F = TypeVar("F", bound=Callable[..., Any])


def each(kind: Any, *, default: str | None = None) -> Callable[[F], F]:
    """Has a function say which settings there are for things of the type ``kind``: by
    name, or a list of those that have a ``name``.

    Whoever asks for a label that nothing else provides gets one that is made as the one
    without a label is, with the settings of that name in place of its own. It is made
    when it is first asked for. The function is called once, when the first is, and has
    its needs filled as a factory's are. ``default`` names the one that the type alone
    stands for.
    """
    if isinstance(kind, str) or label_of(kind) is not None or kind is Setting:
        raise TypeError(f"@each takes a type that is made, and not {name_of(kind)}")

    def record(function: F) -> F:
        check_called_once(function, "@each")
        registry._check(function, "@each")
        registry.CLASSIFIERS.append(Each(function, symbol_of(kind), default))
        return function

    return record


class Each(registry.Classifier):
    """An ``@each``. What its function gives is kept in the container with this as the
    symbol, so it is read once, and nothing else asks for it."""

    stands_for = False

    def __init__(self, function: Any, kind: Any, default: str | None) -> None:
        super().__init__(function, self)
        self.kind, self.default = kind, default
        self.__qualname__ = f"@each {name_of(function)}"

    def _read(self) -> tuple[Any, Any]:
        function = self.made

        @functools.wraps(function)
        def listed(**needs: Any) -> dict[Any, Any]:
            return by_name(function(**needs), self.place)

        @functools.wraps(function)
        async def waited(**needs: Any) -> dict[Any, Any]:
            return by_name(await function(**needs), self.place)

        later = inspect.iscoroutinefunction(inspect.unwrap(function))
        return self.given, waited if later else listed


def by_name(found: Any, place: str) -> dict[Any, Any]:
    """What ``found`` holds by name. No message shows a value, which can be secret."""
    found = value_of(found)
    if isinstance(found, Mapping):
        return dict(found)
    if not isinstance(found, Iterable) or isinstance(found, (str, bytes)):
        raise Miswired(
            f"{place} is an @each, so it gives settings by name, or a list of those "
            f"that have a name, and not {name_of(type(found))}"
        )
    named: dict[Any, Any] = {}
    for number, one in enumerate(found):
        given = one.get("name") if isinstance(one, Mapping) else None
        name = getattr(one, "name", None) if given is None else given
        if not isinstance(name, str):
            raise Miswired(f"number {number} of what {place} gives has no name")
        if name in named:
            raise Miswired(f"{place} gives two that are called {name!r}")
        named[name] = one
    return named
