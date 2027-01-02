"""All that there is of a type, by label: ``container.get_all(Redis)``, and the same as
a need, ``dict[str, Redis]``.

It is what ``container.get`` gives for each of them, so each is the thing that whoever
asks for it alone has. The one without a label is under ``""``.
"""

from __future__ import annotations

import typing
from collections import abc
from typing import TYPE_CHECKING, Annotated, Any

from ..errors import Missing
from ..registry.clients import Client
from ..registry.symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Label,
    all_of,
    fits,
    label_of,
    name_of,
    symbol_of,
    type_of,
)
from .each import NoSuchLabel, all_names

if TYPE_CHECKING:
    from .container import Container

_SHORTEST = (TRANSIENT, SESSION, SINGLETON)


async def get_all(
    container: Container,
    kind: Any,
    path: tuple[Any, ...] = (),
    asker: Any = None,
    pattern: str | None = None,
) -> dict[str, Any]:
    if label_of(kind) is not None:
        raise TypeError(f"all of a type have no one label, and this is {name_of(kind)}")
    path = (*path, dict[str, kind])
    labels = await all_names(container, kind, path)
    found = {
        label: await container.resolve(symbol, path, asker)
        for label, symbol in _symbols(container, kind, labels).items()
        if pattern is None or fits(pattern, label)
    }
    return _there(found)


def get_all_now(
    container: Container, kind: Any, path: tuple[Any, ...], asker: Any
) -> dict[str, Any]:
    """Without an event loop, as ``build_now``."""
    meanings = container.meanings
    if meanings.eaches.of(kind) or (kind is Client and any(meanings.clients.many())):
        raise Missing(
            f"{name_of(dict[str, kind])} needs the event loop to build: its labels are "
            "in settings, which are read then"
        )
    path = (*path, dict[str, kind])
    there = _symbols(container, kind, container.names(kind)).items()
    return _there({name: container._now(each, path, asker) for name, each in there})


def _there(found: dict[str, Any]) -> dict[str, Any]:
    """Without those whose factory has nothing to give."""
    return {label: thing for label, thing in found.items() if thing is not None}


def _symbols(container: Container, kind: Any, labels: list[str]) -> dict[str, Any]:
    fakes = [label_of(each) for each in container.overrides if type_of(each) == kind]
    labels = list(dict.fromkeys((*labels, *filter(None, fakes))))
    there = {label: Annotated[kind, Label(label)] for label in labels}
    return {"": kind, **there} if _has_no_label(container, kind) else there


def _has_no_label(container: Container, kind: Any) -> bool:
    """Whether the type alone stands for one that has no label, and not for a default
    that is there under its own."""
    meanings = container.meanings
    if kind in container.overrides:
        return True
    own, found = meanings.there_are(kind)
    if kind not in own and kind not in found:
        return False
    try:
        meaning = meanings.of(kind)
    except NoSuchLabel:  # it only says how those of an ``@each`` are made
        return False
    return meaning is not None and meaning.symbol == kind


def shortest(container: Container, kind: Any) -> tuple[str | None, Any]:
    """The lifetime of the one that is kept for the shortest time, and that one. Reads
    no settings: those of an ``@each`` are kept as what makes them is."""
    there = list(_symbols(container, kind, container.names(kind)).values())
    lifetimes = {container.lifetime_of(each): each for each in reversed(there)}
    eaches = container.meanings.eaches
    if eaches.of(kind):
        lifetimes.setdefault(eaches._pattern(kind).lifetime, kind)
    return next(
        ((each, lifetimes[each]) for each in _SHORTEST if each in lifetimes),
        (None, kind),
    )


_MANY = (list, tuple, set, frozenset, abc.Mapping, abc.Sequence, abc.Iterable)


def why_not_all(container: Container, wanted: Any, asker: Any) -> str:
    """What to do about a collection that nothing fills, to add to an error."""
    if (kind := all_of(wanted)) is not None:
        return f". There is no {name_of(kind)}{container._why_not(kind, asker)}"
    of = [each for each in typing.get_args(wanted) if each is not ...]
    if typing.get_origin(wanted) not in _MANY or not of or not container.knows(of[-1]):
        return ""
    return f". All that there are come as {name_of(dict[str, symbol_of(of[-1])])}"
