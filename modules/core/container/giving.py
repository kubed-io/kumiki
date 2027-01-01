"""What others make of a setting's value: a wrapper around it, or a function of their
own that gives one. Whoever asks gets a ``Setting`` all the same."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from ..errors import KubedError, Misconfigured
from ..registry.annotations import _parameters
from ..registry.symbols import label_of, need_of
from ..settings.declared import Bound
from ..settings.held import About, Setting
from ..settings.make import Refused


class Gives:
    """Calls ``factory``, and gives what it makes as the setting ``symbol``. What it
    wraps is handed to it as it asks for that: by ``wraps``, the ``Setting``, or by the
    class or the definition, the value."""

    def __init__(
        self,
        factory: Any,
        symbol: Any,
        wraps: Any = None,
        it: Callable[[], Bound] | None = None,
    ) -> None:
        self.factory, self.symbol, self.wraps, self.it = factory, symbol, wraps, it
        self.__wrapped__ = factory  # for its signature, and the place in a message
        self.__module__ = getattr(factory, "__module__", "")
        self.__qualname__ = getattr(factory, "__qualname__", repr(factory))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Gives) and (
            (self.factory, self.symbol, self.wraps)
            == (other.factory, other.symbol, other.wraps)
        )

    def __hash__(self) -> int:
        return hash((self.symbol, self.__qualname__))

    def __call__(self, **given: Any) -> Any:
        below: Setting[Any] | None = None
        for each in _parameters(self.factory) if self.wraps is not None else ():
            if need_of(each.annotation)[0] == self.wraps and each.name in given:
                below = given[each.name]
                if need_of(each.annotation)[0] != self.symbol and below is not None:
                    given[each.name] = below.value
        try:
            made = self.factory(**given)
        except ValueError as error:
            raise self._refused(error, below) from None
        if inspect.isawaitable(made):
            return self._later(made, below)
        return self._as_setting(made, below)

    async def _later(self, made: Any, below: Setting[Any] | None) -> Any:
        try:
            found = await made
        except ValueError as error:
            raise self._refused(error, below) from None
        return self._as_setting(found, below)

    def _as_setting(self, made: Any, below: Setting[Any] | None) -> Any:
        if isinstance(made, Setting):
            return made
        name = label_of(self.symbol) or ""
        if below is None:
            return Setting(name, made, self.__qualname__)
        if made is below.value:
            return below
        return Setting(name, made, below.source, about=_Around(below))

    def _refused(self, error: ValueError, below: Setting[Any] | None) -> Exception:
        if isinstance(error, KubedError):
            return error
        name = label_of(self.symbol) or ""
        refused = Refused((name,), error, below._value if below else None, below)
        if self.it is None:
            return Misconfigured(f"{name}: {refused.said}")
        return self.it().refused(refused, {})


class _Around(About):
    """What is known of a setting whose value a wrapper has changed."""

    def __init__(self, below: Setting[Any]) -> None:
        its = below._about
        self.type, self.default, self.doc = its.type, its.default, its.doc
        self.sensitive, self.hidden = its.sensitive, its.hidden
        self._below = below

    async def again(self, setting: Setting[Any]) -> None:
        # A SecretStr that the wrapper handed on has its new text by this. What it made
        # by itself stays.
        await self._below.resolve()

    def schema(self) -> dict[str, Any]:
        return self._below.schema()
