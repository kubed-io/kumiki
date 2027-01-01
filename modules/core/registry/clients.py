"""``@client``: as ``@provide``, and what it makes is in the list of clients.

So something can go through all of them and know none: an app that connects them before
it serves, or a probe. ``container/clients.py`` finds what each name stands for.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Protocol, TypeVar, overload

from . import registry
from .symbols import SINGLETON, Label, Recipe, name_of

T = TypeVar("T")

Ping = str | Callable[[Any], Any] | None


class Client(Protocol):
    """Whatever an app talks to, by the name that it has in the list of clients:
    ``container.names(Client)``. Getting one by that name gives the very thing that its
    own type gives."""


@overload
def client(made: T, /) -> T: ...
@overload
def client(
    name: str | None = None, /, *, ping: Ping = None, symbol: Any = None
) -> Callable[[T], T]: ...
def client(made: Any = None, /, *, ping: Ping = None, symbol: Any = None) -> Any:
    """Registers a function, or a class, as ``provide`` does, and lists what it makes as
    a client. One is shared by all who ask for it.

    Its name is the function's, or the one that is given: ``@client("broker")``.
    ``ping`` is how to ask whether it is well: a function that takes the client, or the
    name of a method. It is well when that returns, whatever it returns but ``False``.
    Nobody calls it by itself: ``check_clients`` does.
    """
    given = made if isinstance(made, str) else None
    if given == "" or (given and "." in given):
        raise ValueError(f"{given!r} can't be a client's name: it has to be a word")
    if not (ping is None or isinstance(ping, str) or callable(ping)):
        raise TypeError(f"ping= is a function or the name of a method, not {ping!r}")

    def record(made: Any) -> Any:
        name = given or getattr(made, "__name__", "")

        def listed(factory: Any) -> tuple[Any, Recipe]:
            stands = ClientOf(made, factory, ping)
            return Annotated[Client, Label(name)], Recipe(stands, SINGLETON)

        if registry._in_a_class_body(made):
            return registry._Method(made, (symbol, SINGLETON), listed)
        registry.provide(symbol=symbol)(made)
        registry.CLASSIFIERS.append(Listed(made, *listed(made)))
        return made

    return record if made is None or given is not None else record(made)


class ClientOf:
    """What a client's name leads to. The container calls it for nothing: it gives what
    the type of ``factory`` stands for."""

    def __init__(self, made: Any, factory: Any, ping: Ping) -> None:
        self.factory = factory  # as it is registered
        self.ping = ping
        self.__module__, self.__qualname__ = made.__module__, name_of(made)
        self.__wrapped__ = made  # for the place in a message


class Listed(registry.Classifier):
    """A client's name."""

    stands_for = False

    def __init__(self, made: Any, symbol: Any, recipe: Recipe) -> None:
        super().__init__(made, symbol)
        self.symbol, self.recipe = symbol, recipe
