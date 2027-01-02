"""``@reference``: puts who answers a scheme, such as ``op://``, in the container."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from functools import cached_property
from typing import Annotated, Any, TypeVar

from ..interfaces.reference import Reference
from . import records, registry
from .annotations import signature_of
from .hooks import check_called_once
from .marks import SELF, Mark, bound, is_method, mark, own_names
from .symbols import Label, place_of, symbol_of

T = TypeVar("T", bound=Callable[..., Any])

_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")
_POSITIONAL = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)


def reference(*schemes: str, each_time: bool = False) -> Callable[[T], T]:
    """Has a function answer a scheme, or a method of a class that is in the container,
    or a class with ``__call__``. It is called with each URI of it, as its first
    parameter, and gives the text that is there, or its bytes in UTF-8:

        @reference("op")
        async def op(uri: str, client: OnePassword) -> str:
            return await client.read(uri)

    Its other parameters are needs, which are built when the first such URI is asked
    for, and shared. It raises ``NotFound`` when nothing is there. An app's goes before
    a module's, and that before the core's.

    One that isn't async answers ``config.get`` too, which waits for nothing, when what
    it needs isn't async either.

    What it gives for a setting stays until that is resolved again. With
    ``each_time=True`` it is asked whenever the value of a secret is got, as a mounted
    file can change, and nobody has to wait for it. So it isn't async, and has to be
    quick.
    """
    for each in schemes or (None,):
        if not isinstance(each, str) or not _SCHEME.fullmatch(each):
            raise ValueError(f'@reference takes a scheme, as in "op", and not {each!r}')

    def record(made: Any) -> Any:
        _check(made, each_time)
        for each in schemes:
            if is_method(made):
                mark(made, Mark(Reference, each, _method(each, each_time)))
            else:
                its = (made, "__call__", made) if inspect.isclass(made) else None
                registry.CLASSIFIERS.append(_Answers(made, each, each_time, its))
        return made

    return record


def _method(
    scheme: str, each_time: bool
) -> Callable[[type, str, Any], registry.Classifier]:
    return lambda cls, name, symbol: _Answers(
        getattr(cls, name), scheme, each_time, (cls, name, symbol)
    )


def _check(made: Any, each_time: bool) -> None:
    function, in_class = getattr(made, "__func__", made), is_method(made)
    if not in_class:
        registry._check(made, "@reference")
    member = made
    if inspect.isclass(made):
        if "__call__" not in own_names(made):
            raise TypeError(f"{place_of(made)} has no __call__, so it answers nothing")
        member, in_class = inspect.getattr_static(made, "__call__"), True
        function = getattr(member, "__func__", member)
    check_called_once(function, "@reference")
    parameters = [*signature_of(function).parameters.values()]
    if in_class and not isinstance(member, staticmethod):
        parameters = parameters[1:]
    if not parameters or parameters[0].kind not in _POSITIONAL:
        raise TypeError(f"{place_of(function)} has no first parameter for the URI")
    if each_time and inspect.iscoroutinefunction(inspect.unwrap(function)):
        raise TypeError(
            f"{place_of(function)} is async, and who gets the value of a secret can't "
            "wait: leave each_time=True out"
        )


class _Answers(registry.Classifier):
    stands_for = False

    def __init__(
        self,
        made: Any,
        scheme: str,
        each_time: bool,
        of: tuple[type, str, Any] | None = None,
    ) -> None:
        """``of`` is the class of a method, its name there, and what the object is got
        by."""
        super().__init__(made, Annotated[Reference, Label(scheme)])
        self.of, self.give = of, _Making(made, each_time, of)
        if made is (of and of[0]):  # so that its other methods count
            self.owner, self.attribute = made, "__call__"

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), self.give

    @property
    def place(self) -> str:
        return records.place_in(*self.of) if self.of else place_of(self.made)


class _Making:
    """Makes the ``Reference``. It needs what the function does, but for the URI, and
    the object of a method."""

    def __init__(self, made: Any, each_time: bool, of: Any) -> None:
        self.__wrapped__, self.each_time, self._of = made, each_time, of
        self.__module__, self.__qualname__ = made.__module__, made.__qualname__
        if of:
            self.__module__ = of[0].__module__
            self.__qualname__ = f"{of[0].__qualname__}.{of[1]}"

    @cached_property
    def _function(self) -> Any:
        return bound(*self._of) if self._of else self.__wrapped__

    @property
    def __signature__(self) -> inspect.Signature:
        # Not before it is needed: a name in it can be defined further down.
        whole = signature_of(self._function)
        return whole.replace(parameters=list(whole.parameters.values())[1:])

    def __call__(self, /, **needs: Any) -> Reference:
        function = self._function
        if own := getattr(function, SELF, None):
            function = getattr(needs.pop(own), self._of[1])
        return _Answer(function, needs, self.each_time)


class _Answer(Reference):
    def __init__(self, function: Any, needs: dict[str, Any], each_time: bool) -> None:
        self.function, self.needs, self.each_time = function, needs, each_time

    def __call__(self, uri: str) -> Any:
        return self.function(uri, **self.needs)
