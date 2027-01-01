"""``@client``: as ``@provide``, and what it makes is in the list of clients.

So something can go through all of them and know none: an app that starts them before it
serves, or a probe. ``container/clients.py`` finds what each name stands for, and
``Clients`` is the service over them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Protocol, TypeVar, overload

from . import registry
from .symbols import SINGLETON, Label, Recipe, name_of

T = TypeVar("T")

Way = str | Callable[[Any], Any] | None


class Client(Protocol):
    """Whatever an app talks to, by the name that it has in the list of clients:
    ``container.names(Client)``. Getting one by that name makes it, as its own type
    does, and it is the very same thing.

    One can have each of these, and none needs them: ``start`` logs in or opens a
    connection, ``stop`` says goodbye, and ``ping`` asks whether it works. What a
    library calls them is for ``@client`` to say. Nothing calls them but the app's own
    code, one by one or with ``Clients``.
    """


@overload
def client(made: T, /) -> T: ...
@overload
def client(
    name: str | None = None,
    /,
    *,
    start: Way = None,
    stop: Way = None,
    ping: Way = None,
    symbol: Any = None,
) -> Callable[[T], T]: ...
def client(
    made: Any = None,
    /,
    *,
    start: Way = None,
    stop: Way = None,
    ping: Way = None,
    symbol: Any = None,
) -> Any:
    """Registers a function, or a class, as ``provide`` does, and lists what it makes as
    a client. One is shared by all who ask for it.

        @client(start="connect", stop="aclose")
        def broker(broker: Property[BrokerConfig]) -> Broker:
            return Broker(broker.url)

    Its name is the function's, or the one that is given: ``@client("broker")``.
    ``start``, ``stop`` and ``ping`` say how that is done: by the name of a method, or
    by a function that takes the client. Without that it is the method of that very
    name, if its class has one. It is well when ``ping`` returns, whatever it returns
    but ``False``.
    """
    given = made if isinstance(made, str) else None
    if given == "" or (given and "." in given):
        raise ValueError(f"{given!r} can't be a client's name: it has to be a word")
    ways = {"start": start, "stop": stop, "ping": ping}
    for name, way in ways.items():
        if not (way is None or isinstance(way, str) or callable(way)):
            raise TypeError(
                f"{name}= is a function or the name of a method, not {way!r}"
            )

    def record(made: Any) -> Any:
        name = given or getattr(made, "__name__", "")

        def listed(factory: Any) -> tuple[Any, Recipe]:
            stands = ClientOf(made, factory, ways)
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

    def __init__(self, made: Any, factory: Any, ways: dict[str, Way]) -> None:
        self.factory = factory  # as it is registered
        self.ways = ways  # to start, stop and ping it
        self.__module__, self.__qualname__ = made.__module__, name_of(made)
        self.__wrapped__ = made  # for the place in a message


class Listed(registry.Classifier):
    """A client's name."""

    stands_for = False

    def __init__(self, made: Any, symbol: Any, recipe: Recipe) -> None:
        super().__init__(made, symbol)
        self.symbol, self.recipe = symbol, recipe
