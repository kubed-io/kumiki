"""What a library recorded, as it is in one container (``registry/records.py``)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Generic, NamedTuple, TypeVar

from ..registry.records import Given
from ..registry.symbols import Label
from .changes import APP, CORE

if TYPE_CHECKING:
    from .container import Container

T = TypeVar("T")


class Record(NamedTuple, Generic[T]):
    """One thing of a type. ``label`` is the one that it has by now, and ``apps`` is
    whether the app registered it or moved it there, and so goes before a plugin."""

    label: str
    thing: T
    apps: bool


def records(container: Container, kind: type[T], use: bool) -> list[Record[T]]:
    meanings = container.meanings
    own, found = meanings.there_are(kind)
    listed = []
    for label in meanings.labels(kind):
        symbol = Annotated[kind, Label(label)]
        ranks = map(meanings._rank, found.get(symbol, ()))
        apps = symbol in own or max(ranks, default=CORE) >= APP
        listed.append(Record(label, _thing(container, symbol, use), apps))
    return listed


def _thing(container: Container, symbol: Any, use: bool) -> Any:
    if not use and symbol not in container.overrides:
        meaning = container.meanings.of(symbol)
        factory = meaning.recipe.factory if meaning and meaning.recipe else None
        if isinstance(factory, Given):
            return factory.thing
    return container._now(symbol, (), None)
