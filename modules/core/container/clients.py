"""The list of clients in one container: what each name stands for, and which are made.

A name leads to a type, and whatever that stands for by now is the client. When its type
has an ``@each``, the client ``broker`` has ``broker.orders`` and others beside it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple

from ..errors import Missing
from ..registry.clients import Client, ClientOf
from ..registry.symbols import Label, label_of, type_of
from .each import NoSuchLabel, all_names, one_of

if TYPE_CHECKING:
    from .container import Container
    from .meanings import Meaning, Meanings


class MadeClient(NamedTuple):
    """A client that is there by now. ``of`` is what ``@client`` said of it, or None."""

    name: str
    symbol: Any
    thing: Any
    of: ClientOf | None


class ClientNames:
    def __init__(self, meanings: Meanings) -> None:
        self.meanings = meanings

    def stands_for(self, client: ClientOf) -> tuple[Any, bool]:
        """The symbol of what ``client`` lists, and whether others are made as that is:
        it has no label, or had none before it was moved."""
        meanings = self.meanings
        for each in meanings._classifiers():
            if each.made == client.factory and each.stands_for and each.live:
                traced = meanings.changes.trace(each)
                symbol = traced.had[-1]  # what has the place of one that is gone
                return symbol, any(label_of(had) is None for had in traced.had)
        raise LookupError(client.__qualname__)  # it is registered with its client

    def one(self, key: Any) -> Any:
        """The symbol of ``broker.orders``, or None when ``key`` is no such name."""
        name, dot, label = (label_of(key) or "").partition(".")
        if type_of(key) is not Client or not dot:
            return None
        meaning = self.meanings._choose(Annotated[Client, Label(name)])
        kind = self._kind(meaning)
        return None if kind is None else Annotated[kind, Label(label)]

    def _kind(self, meaning: Meaning | None) -> Any:
        """The type that has an ``@each``, when ``meaning`` is the client that the
        others are made as."""
        factory = meaning.recipe.factory if meaning and meaning.recipe else None
        if not isinstance(factory, ClientOf):
            return None
        symbol, is_pattern = self.stands_for(factory)
        kind = type_of(symbol)
        return kind if is_pattern and self.meanings.eaches.of(kind) else None

    def there(self, labels: list[str]) -> list[str]:
        """Those of ``labels`` that something is behind, and each thing once: by the
        name that the app gives it, if it has one."""
        found: dict[Any, str] = {}
        for label in labels:
            key = Annotated[Client, Label(label)]
            try:
                meaning = self.meanings.anew(key)
            except NoSuchLabel:
                continue
            except Exception:  # noqa: BLE001 - whoever asks for it is told
                found[key] = label
                continue
            if meaning is not None:
                found.pop(meaning.symbol, None)
                found[meaning.symbol] = label
        return list(found.values())

    def many(self) -> Iterator[tuple[str, Any, ClientOf]]:
        """Each client that there can be many of, with its type."""
        for label in self.meanings.all_labels(Client):
            meaning = self.meanings._choose(Annotated[Client, Label(label)])
            if (kind := self._kind(meaning)) is not None:
                yield label, kind, meaning.recipe.factory  # type: ignore[union-attr]

    async def names(
        self, container: Container, path: tuple[Any, ...] = ()
    ) -> list[str]:
        """Every client by name, those of every ``@each`` too, whose settings it
        reads."""
        names = container.names(Client)
        seen = set()
        for name in names:
            try:
                seen.add(self.meanings.anew(Annotated[Client, Label(name)]).symbol)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001 - as above
                continue
        for client, kind, _ in self.many():
            labels = set(container.names(kind))
            for label in await all_names(container, kind, path):
                symbol = Annotated[kind, Label(label)]
                if symbol not in seen and label not in labels:
                    seen.add(symbol)
                    names.append(f"{client}.{label}")
        return names

    def symbol(self, name: str) -> Any:
        """What the client ``name`` is kept under, or an error when there is none."""
        key = Annotated[Client, Label(name)]
        if key in self.meanings.overrides:
            return key
        if (meaning := self.meanings.of(key)) is None:
            raise Missing(f"there is no client {name!r}, and no other")
        return meaning.symbol

    def made(self, container: Container) -> list[MadeClient]:
        """Each client that is there by now, in the order that they were made, so that
        one comes after those that it was made with. Makes and reads nothing."""
        there = {**container.values, **container.built, **container.overrides}
        found: dict[Any, MadeClient] = {}
        for name in container.names(Client):
            try:
                symbol = self.symbol(name)
                chosen = self.meanings._choose(Annotated[Client, Label(name)])
            except Exception:  # noqa: BLE001 - what can't be told isn't made
                continue
            if symbol in there:
                of: Any = chosen.recipe.factory if chosen and chosen.recipe else None
                of = of if isinstance(of, ClientOf) else None
                found[symbol] = MadeClient(name, symbol, there[symbol], of)
        for client, kind, factory in self.many():
            for symbol in list(container.built):
                if type_of(symbol) != kind or symbol in found:
                    continue
                if one_of(self.meanings.built.get(symbol)) is not None:
                    name = f"{client}.{label_of(symbol)}"
                    found[symbol] = MadeClient(name, symbol, there[symbol], factory)
        inorder = (found[symbol] for symbol in there if symbol in found)
        return [each for each in inorder if each.thing is not None]
