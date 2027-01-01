"""Traits: what a class offers beside its own, without extending anything.

A trait is a class that is handed its host's object, and says by an interface what it
needs of it: ``def __init__(self, of: Host[Resource])``. ``@traits`` gives its public
methods to a class, commands and others, so that the class has them as its own. An app
and a module define their own traits. The core has none.
"""

from __future__ import annotations

import abc
import functools
import inspect
import sys
import typing
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any, TypeVar

from ..errors import Miswired
from . import registry
from .annotations import (
    TRAITS,
    Kit,
    _evaluated,
    _globals_of,
    _parameters,
    annotated,
    kit_of,
    signature_of,
)
from .symbols import is_host, name_of, place_of, type_of

T = TypeVar("T")

TRAIT = "__kubed_trait__"  # on a method that came from one: which
HELD = "__kubed_held__"  # on an object: its traits


class _Held:
    """The traits of one object. A copy of that object gets traits of its own."""

    def __init__(self, host: Any, needs: dict[type, dict[str, Any]]) -> None:
        self.host = host
        self.needs = needs
        self.made: dict[type, Any] = {}


# The class that is being built, and what its traits need, so that a constructor can
# use them.
_BUILDING: ContextVar[tuple[type, dict[type, dict[str, Any]]] | None] = ContextVar(
    "_BUILDING", default=None
)


def traits(*chosen: type) -> Callable[[type[T]], type[T]]:
    """Gives a class the public methods of each of ``chosen``.

    What the class writes goes first, then its traits', and then what it inherits. So it
    can write one of its own, which gets at the trait's by ``trait_of``, or take one
    away with ``delete = None``. Two traits that offer the same are refused, whichever
    is written first.
    """
    for each in chosen:
        check_trait(each)
    chosen = _nearest(chosen)

    def record(cls: type[T]) -> type[T]:
        if not inspect.isclass(cls):
            raise TypeError(f"@traits is for a class, and not {place_of(cls)}")
        if not cls.__dictoffset__:
            raise TypeError(_NO_ROOM.format(place_of(cls)))
        own = {*vars(cls), *annotated(cls)}
        given: dict[str, tuple[type, Any]] = {}
        for trait in chosen:
            for name, member in _public(trait).items():
                if name in own:
                    continue
                first, same = given.setdefault(name, (trait, member))
                if same is not member:
                    raise TypeError(
                        f"{name_of(first)} and {name_of(trait)} both offer {name!r} to "
                        f"{place_of(cls)}: write one of its own"
                    )
        for name, (trait, member) in given.items():
            setattr(cls, name, _handed(trait, name, member))
        setattr(cls, TRAITS, _nearest((*getattr(cls, TRAITS, ()), *chosen)))
        registry.TRAITED.append(registry.Recorded(cls))
        return abc.update_abstractmethods(cls)

    return record


_NO_ROOM = "{} has __slots__, and nowhere to keep its traits"


def _nearest(found: tuple[type, ...]) -> tuple[type, ...]:
    """Without those that another one extends, which has all of theirs."""
    return tuple(
        each
        for each in dict.fromkeys(found)
        if not any(other is not each and issubclass(other, each) for other in found)
    )


def check_trait(cls: Any) -> None:
    if not inspect.isclass(cls) or not is_trait(cls, unread=True):
        raise TypeError(
            f"{name_of(cls)} is no trait: no parameter of it is a Host[...]"
        )
    if hasattr(cls, "__aenter__"):
        raise TypeError(
            f"{place_of(cls)} is a trait, and nothing opens or closes one. Let it need "
            "what has to be opened"
        )


def is_trait(cls: Any, unread: bool = False) -> bool:
    """Whether ``cls`` has a host. ``unread`` is the answer when its parameters name
    what is defined further down, and no ``Host[...]`` is written there."""
    try:
        return host_of(cls) is not None
    except NameError:
        return unread or "Host[" in str(signature_of(cls))


def has_trait(cls: Any, trait: type) -> bool:
    return inspect.isclass(cls) and _found(cls, trait) is not None


def _found(cls: type, trait: type) -> type | None:
    """Which trait of ``cls`` is a ``trait``: that one, or one that extends it."""
    return next((t for t in getattr(cls, TRAITS, ()) if issubclass(t, trait)), None)


def with_traits() -> list[type]:
    """The classes that have any, and what extends them, each as its file has it now:
    ``@dataclass(slots=True)`` makes another class of the one that it is given."""
    left = [each.function for each in list(registry.TRAITED) if each.live]
    found: dict[type, None] = {}
    while left:
        cls = left.pop(0)
        left += type.__subclasses__(cls)
        now: Any = sys.modules.get(cls.__module__)
        for part in cls.__qualname__.split("."):
            now = getattr(now, part, None)
        same = inspect.isclass(now) and now.__qualname__ == cls.__qualname__
        found[now if same else cls] = None
    return list(found)


def _public(trait: type) -> dict[str, Any]:
    """The methods that ``trait`` offers, each as the nearest class has it."""
    found = {
        name: member
        for base in reversed(trait.__mro__[:-1])
        for name, member in vars(base).items()
        if not name.startswith("_")
    }
    return {name: member for name, member in found.items() if _is_method(member)}


def _is_method(member: Any) -> bool:
    if isinstance(member, (classmethod, staticmethod)):
        return True
    bound = hasattr(type(member), "__get__")  # what functools.cache gives is too
    return callable(member) and bound and not inspect.isclass(member)


def _handed(trait: type, name: str, member: Any) -> Any:
    """The method of a class that hands on to the one of its trait."""
    if isinstance(member, staticmethod):
        copied = staticmethod(member.__func__)
        setattr(copied, TRAIT, trait)
        return copied

    @functools.wraps(getattr(member, "__func__", member))
    def method(self: Any, *args: Any, **kwargs: Any) -> Any:
        return getattr(trait_of(self, trait), name)(*args, **kwargs)

    setattr(method, TRAIT, trait)
    return method


def trait_of(host: Any, trait: type[T]) -> T:
    """The ``trait`` of ``host``, always the same one. It is for whatever knows the
    trait and not the class, and for a method that is written over the trait's and wants
    that one too: ``trait_of(self, Readable).get(name)``."""
    cls = type(host)
    found = _found(cls, trait)
    if found is None:
        raise TypeError(f"{name_of(cls)} has no trait {name_of(trait)}")
    if not hasattr(host, "__dict__"):
        raise TypeError(_NO_ROOM.format(place_of(cls)))
    held = vars(host).get(HELD)
    if held is None or held.host is not host:
        building = _BUILDING.get()
        needs = building[1] if building and building[0] is cls else {}
        held = vars(host)[HELD] = _Held(host, held.needs if held else needs)
    if found not in held.made:
        held.made.setdefault(found, lent(host, found, held.needs.get(found)))
    return held.made[found]


def lent(host: Any, trait: type[T], needs: dict[str, Any] | None) -> T:
    """A new ``trait`` for ``host``, with what else it ``needs``."""
    parameter = host_of(trait)
    assert parameter is not None  # as check_trait found
    _check(trait, _evaluated(type_of(parameter.annotation), _globals_of(trait)), host)
    if needs is None and (left := _without_default(kit_of(trait))):
        cls = name_of(type(host))
        raise Miswired(
            f"{name_of(trait)} needs {' and '.join(left)}, which the container finds "
            f"when it builds a {cls} itself. This one was made by other code: ask the "
            f"container for {cls}, and register no function that makes it"
        )
    return make(trait, {parameter.name: host, **(needs or {})})


def _without_default(kit: type[Kit] | None) -> list[str]:
    return [p.name for p in _parameters(kit) if p.default is p.empty] if kit else []


def make(factory: Any, kwargs: dict[str, Any]) -> Any:
    """What ``factory`` gives. An object of a class with traits keeps what they need."""
    needs = {
        each.trait: each.needs for each in kwargs.values() if isinstance(each, Kit)
    }
    if not needs or not getattr(factory, TRAITS, ()):
        return factory(**kwargs)
    token = _BUILDING.set((factory, needs))
    try:
        made = factory(**{n: v for n, v in kwargs.items() if not isinstance(v, Kit)})
    finally:
        _BUILDING.reset(token)
    if hasattr(made, "__dict__"):  # without, whoever uses a trait of it is told
        vars(made).setdefault(HELD, _Held(made, needs))
    return made


def host_of(cls: Any) -> inspect.Parameter | None:
    """The parameter of ``cls`` that is handed its host, for a trait."""
    return next((p for p in _parameters(cls) if is_host(p.annotation)), None)


def _check(trait: type, wanted: Any, host: Any) -> None:
    """An error when ``host`` hasn't got what ``trait`` needs of it. Nothing of it is
    called to find out."""
    wanted = typing.get_origin(wanted) or wanted
    if not getattr(wanted, "_is_protocol", False):
        return
    names: dict[str, None] = {}
    for base in wanted.__mro__:
        if getattr(base, "_is_protocol", False) and base.__module__ != "typing":
            own = {*annotated(base), *vars(base)}
            names |= {each: None for each in sorted(own) if not each.startswith("_")}
    if missing := [each for each in names if not _has(host, each)]:
        raise Miswired(
            f"{name_of(type(host))} has no {' and no '.join(missing)}, which "
            f"{name_of(trait)} needs of its host"
        )


def _has(host: Any, name: str) -> bool:
    absent = object()
    if inspect.getattr_static(host, name, absent) is not absent:
        return True
    return hasattr(type(host), "__getattr__") and hasattr(host, name)
