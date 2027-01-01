"""The needs of a function that somebody else calls, such as a web framework.

The container fills some of its parameters, and the rest are for whoever calls it. Which
is which is worked out once, and the needs are filled for each call.
"""

from __future__ import annotations

import inspect
from functools import cached_property
from typing import Any

from ..registry.annotations import _parameters
from ..registry.symbols import type_of
from ..settings.held import Setting
from .container import Container, _may_be_none
from .each import NoSuchName


class Needs(dict[str, Any]):
    """The symbol of each parameter that the container fills, by its name. Whoever takes
    one out fills it, and it is in ``left`` from then on."""

    def __init__(self, container: Container, function: Any) -> None:
        self.container, self.function = container, function
        self._keys: dict[str, Any] = {}  # those of the config, until one is checked
        for each in _parameters(function):
            if (need := container.meanings.need(each, function)) is not None:
                self[each.name] = need
                if type_of(need) is Setting:
                    self._keys[each.name] = each.annotation

    @cached_property
    def signature(self) -> inspect.Signature:
        """The whole of the function's, with every annotation read."""
        return inspect.signature(self.function, eval_str=True)

    @property
    def left(self) -> list[inspect.Parameter]:
        """The parameters that are for whoever calls the function."""
        return [p for p in self.signature.parameters.values() if p.name not in self]

    async def fill(self) -> dict[str, Any]:
        """What to call the function with, beside what is ``left``. What lives for one
        call is closed with the one that is open: ``async with container.in_call()``.
        With none open, what has to be closed is an error."""
        box, function, filled = self.container, self.function, {}
        while self._keys:
            name, asked = next(iter(self._keys.items()))
            if name in self:
                box.meanings.settings.check(asked, function)
            del self._keys[name]
        for name, symbol in self.items():
            try:
                filled[name] = await box.resolve(symbol, (), function)
            except NoSuchName as error:
                if error.symbol != symbol or not _may_be_none(function, name):
                    raise
                filled[name] = None
        return filled
