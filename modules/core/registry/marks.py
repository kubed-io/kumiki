"""What a decorator leaves on a method: what becomes of it in each class that has it.

A method is called on an object, and a base class or a trait can be many classes'. So
nothing is registered when it is decorated. It counts for a class that is in a
container, whatever put it there (``container/methods.py``).
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, NamedTuple
from weakref import WeakKeyDictionary

from ..errors import Miswired
from . import registry
from .access import access_in, access_of, with_access
from .annotations import TRAITS
from .symbols import name_of, place_of
from .traits import TRAIT

MARKS = "__kubed_marks__"
SELF = "__kubed_self__"  # on a bound function: its parameter for the object


class Mark(NamedTuple):
    """``make(cls, attribute, symbol)`` gives the classifier of a thing of the type
    ``kind``, for the method ``attribute`` of what ``symbol`` stands for. ``label`` is
    the one that the thing has, or None when that depends on the class."""

    kind: type
    label: str | None
    make: Callable[[type, str, Any], registry.Classifier]


def is_static(member: Any) -> bool:
    return isinstance(member, (classmethod, staticmethod))


def is_method(made: Any) -> bool:
    """Whether ``made`` was written in a class, which isn't there yet."""
    outer = getattr(made, "__qualname__", "").rpartition(".")[0]
    return bool(outer) and not outer.endswith("<locals>") and not inspect.isclass(made)


def mark(method: Any, *marks: Mark) -> None:
    inner = method.__func__ if is_static(method) else method
    setattr(inner, MARKS, (*vars(inner).get(MARKS, ()), *marks))
    registry.KINDS.update(each.kind for each in marks)
    registry.MARKED.append(registry.Recorded(inner))


def own_names(cls: type) -> list[str]:
    """The names in ``cls`` and its bases, but for ``object``. What goes first comes
    last: a base, then what traits gave a class, and then what it has itself."""
    found: list[str] = []
    for base in reversed(cls.__mro__[:-1]):
        members = vars(base)
        found += sorted(members, key=lambda name: not hasattr(members[name], TRAIT))
    return list(dict.fromkeys(reversed(found)))[::-1]


def marks_of(cls: type, attribute: str) -> tuple[Mark, ...]:
    """For each kind the nearest marks, so that a method that overrides one is that
    too."""
    if getattr(cls, attribute, None) is None:  # taken away
        return ()
    found: dict[type, tuple[Mark, ...]] = {}
    for base in cls.__mro__:
        member = vars(base).get(attribute)
        inner = getattr(member, "__func__", None) if is_static(member) else member
        # Not getattr, which some objects answer for any name.
        nearest = inspect.getattr_static(inner, MARKS, ())
        for kind in {each.kind for each in nearest} - set(found):
            found[kind] = tuple(each for each in nearest if each.kind is kind)
    for trait in getattr(cls, TRAITS, ()):  # it is written over the trait's
        for each in marks_of(trait, attribute):
            if each.kind not in found:
                found[each.kind] = marks_of(trait, attribute)
    return tuple(dict.fromkeys(mark for marks in found.values() for mark in marks))


_MARKED: WeakKeyDictionary[type, list[tuple[str, Mark]]] = WeakKeyDictionary()


def marked(cls: type) -> list[tuple[str, Mark]]:
    """The methods of ``cls`` that something becomes of, its bases' and its traits' too,
    each with its name."""
    if cls not in _MARKED:
        found: dict[Any, tuple[str, Mark]] = {}
        for name in own_names(cls) if _has_a_mark(cls) else ():
            for each in marks_of(cls, name):
                found[each.kind, each.label or (name,)] = name, each
        for name, each in found.values():
            if each.label is not None:
                _check_two_traits(cls, each, name)
        _MARKED[cls] = list(found.values())
    return _MARKED[cls]


def _has_a_mark(cls: type) -> bool:
    """Whether there is any, which there isn't on most classes that every app asks
    about."""
    for base in cls.__mro__:
        for member in vars(base).values():
            inner = member.__func__ if is_static(member) else member
            try:  # not getattr, which one of pydantic's answers with an error
                own = object.__getattribute__(inner, "__dict__")
            except AttributeError:
                continue
            if isinstance(own, dict) and MARKS in own:
                return True
    return any(map(_has_a_mark, getattr(cls, TRAITS, ())))


def _check_two_traits(cls: type, mark: Mark, chosen: str) -> None:
    """An error when ``chosen`` has its label only because its trait came after another
    one that has it too."""

    def origin(name: str) -> tuple[type | None, Any]:
        base = next((each for each in cls.__mro__ if name in vars(each)), None)
        return base, getattr(vars(base).get(name), TRAIT, None) if base else None

    def has_it(name: str) -> bool:
        return any(each[:2] == mark[:2] for each in marks_of(cls, name))

    where, trait = origin(chosen)
    for name in own_names(cls) if trait else ():
        base, other = origin(name)
        if base is where and other not in (None, trait) and has_it(name):
            raise TypeError(
                f"{name_of(other)} and {name_of(trait)} both have a "
                f"{name_of(mark.kind).lower()} {mark.label!r} for {place_of(cls)}: "
                "write one of its own"
            )


def bound(cls: type, attribute: str, symbol: Any) -> Any:
    """The method as a function that needs its object, as any function needs a thing. So
    whoever fills the needs of functions does that for it, and what is left of its
    parameters is for whoever calls it. It is of the same kind: async, a generator."""
    method, access = getattr(cls, attribute), access_in(cls, attribute)
    if is_static(inspect.getattr_static(cls, attribute)):  # which needs no object
        if access is None or access == access_of(method):
            return method
        of_it = functools.update_wrapper(functools.partial(method), method)
        return with_access(of_it, access)
    signature = inspect.signature(method, eval_str=True)
    if not signature.parameters:
        raise Miswired(f"{place_of(method)} is a method, and takes no self")
    own, *rest = signature.parameters.values()
    # The one that a trait gave a class hands on, and is never async itself.
    inner = method.__wrapped__ if hasattr(method, TRAIT) else method

    def found(given: dict[str, Any]) -> Any:
        return getattr(given.pop(own.name), attribute)(**given)

    async def waited(**given: Any) -> Any:
        return await found(given)

    async def streamed(**given: Any) -> Any:
        async for each in found(given):
            yield each

    def yielded(**given: Any) -> Any:
        return (yield from found(given))

    def called(**given: Any) -> Any:
        return found(given)

    made: Any = called
    if inspect.iscoroutinefunction(inner):
        made = waited
    elif inspect.isasyncgenfunction(inner):
        made = streamed
    elif inspect.isgeneratorfunction(inner):
        made = yielded
    made.__wrapped__ = method  # for the place in a message, and its globals
    made.__module__, made.__doc__ = method.__module__, method.__doc__
    made.__name__, made.__qualname__ = attribute, f"{cls.__qualname__}.{attribute}"
    needed = own.replace(kind=own.KEYWORD_ONLY, annotation=symbol)
    at = next((n for n, p in enumerate(rest) if p.kind is p.VAR_KEYWORD), len(rest))
    made.__signature__ = signature.replace(parameters=[*rest[:at], needed, *rest[at:]])
    hints = {p.name: p.annotation for p in rest if p.annotation is not p.empty}
    if signature.return_annotation is not signature.empty:
        hints["return"] = signature.return_annotation
    made.__annotations__ = hints
    setattr(made, SELF, own.name)
    return with_access(made, access) if access else made
