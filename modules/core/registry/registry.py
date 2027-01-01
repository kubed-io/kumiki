"""``@provide`` and ``@wrap``, and what they record: one classifier for each thing that
is registered.

There is one list in a process, so every container sees what a module adds, however late
it is loaded. It holds nothing that was built, and nothing can be asked of it: what is
built belongs to a container.
"""

from __future__ import annotations

import functools
import inspect
import math
import sys
import typing
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Generator,
    Iterator,
)
from contextlib import (
    AbstractAsyncContextManager,
    AbstractContextManager,
    asynccontextmanager,
    contextmanager,
)
from typing import Any, TypeVar, overload

from .annotations import _parameters, returned
from .symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Recipe,
    by_name,
    is_asked,
    label_of,
    name_of,
    place_of,
    symbol_of,
)

T = TypeVar("T")

_YIELDS = (Iterator, AsyncIterator, Generator, AsyncGenerator)
_OPENS = (AbstractContextManager, AbstractAsyncContextManager)


class Recorded:
    """Something that a decorator recorded when its file was imported."""

    def __init__(self, function: Any, file: str | None = None) -> None:
        self.function = function
        self.file: str = file or getattr(function, "__module__", None) or ""
        self._load = load_of(self.file)

    @property
    def live(self) -> bool:
        """Whether its file is still the one that was loaded then. A reload records
        everything in it again, and an import that failed records only a part."""
        return self._load is load_of(self.file)


class Classifier(Recorded):
    """What is known of one thing before it is built.

    ``symbol`` and ``recipe`` are there once ``read`` has read the annotation, which is
    when something is looked for and not when this is made (RULE-28). One that ``wraps``
    adds to what its symbol stands for, and doesn't fill it.
    """

    stands_for = True  # what gives it. A command is only made from its class
    module: type | None = None  # what gave it to one container alone, if a module did

    def __init__(
        self,
        made: Any,
        symbol: Any,
        lifetime: str = SINGLETON,
        by: Any = None,
        ttl: float = math.inf,
        *,
        wraps: bool = False,
    ):
        super().__init__(made)
        self.made = made
        self.wraps = wraps
        self.recipe: Recipe | None = None
        self.given = symbol
        self._how = (lifetime, by, ttl)

    @property
    def place(self) -> str:
        return place_of(self.made)

    def read(self) -> Any:
        """The symbol. Whatever evaluating the annotation raises comes through, and it
        is read again the next time."""
        if self.recipe is None:
            self.symbol, factory = self._read()
            self.recipe = Recipe(factory, *self._how)
        return self.symbol

    def _read(self) -> tuple[Any, Any]:
        made = self.made
        if inspect.isclass(made):
            return symbol_of(made if self.given is None else self.given), made
        inner, waits = inspect.unwrap(made), yields(made)
        gives, origin = self.given, None
        if gives is None:
            gives = returned(made)
            origin = typing.get_origin(gives)
            if origin in _OPENS and self._how[0] != TRANSIENT and not self.wraps:
                raise TypeError(
                    "it gives a context manager, and what is shared isn't entered by "
                    "anybody: return what is inside it"
                )
            if origin in _OPENS or (waits and origin in _YIELDS):
                gives = typing.get_args(gives)[0]
            elif waits:
                raise TypeError("it yields, and its return type is no Iterator[...]")
            if gives is None:
                raise TypeError("it has no return type")
            gives = self._named(gives)
        if inspect.isasyncgenfunction(made):
            factory = asynccontextmanager(made)
        elif inspect.isgeneratorfunction(made):
            factory = _entered(contextmanager(made))
        elif origin is AbstractContextManager or inspect.isgeneratorfunction(inner):
            factory = _entered(made)
        else:
            factory = made
        return symbol_of(gives), factory

    def _named(self, gives: Any) -> Any:
        """A ``Setting[...]`` without a label is the one that a wrapper asks for, or has
        the name of the function that gives it."""
        if not is_asked(gives) or label_of(gives) is not None:
            return gives
        if not self.wraps:
            return by_name(gives, self.made.__name__)
        asked = [p.annotation for p in _parameters(self.made) if is_asked(p.annotation)]
        if len(asked) != 1:
            raise TypeError(
                "it doesn't say which setting it wraps: "
                '@wrap(symbol=Annotated[Setting, Label("its_name")])'
            )
        return asked[0]


class Unreadable(str):
    """Why a classifier's symbol can't be read. No type is equal to it."""


def read_of(classifier: Any) -> Any:
    try:
        return classifier.read()
    except Exception as error:  # noqa: BLE001 - it is for whoever finds nothing
        return Unreadable(error)


def load_of(file: str) -> Any:
    """The spec that ``file`` was loaded by, which is a new one for each load."""
    return getattr(sys.modules.get(file), "__spec__", None)


def _entered(factory: Any) -> Any:
    """``factory``, which gives a context manager that isn't async, as one that gives an
    async one: the container enters no other, since many clients are both a client and a
    context manager."""

    @asynccontextmanager
    @functools.wraps(factory)
    async def opened(**kwargs: Any) -> AsyncIterator[Any]:
        made = factory(**kwargs)
        with await made if inspect.isawaitable(made) else made as value:
            yield value

    return opened


class _TheContainer:
    """What a factory of the core's own asks for its container by."""


THE_CONTAINER = _TheContainer


# Append-only. A container reads its length to know that something came.
CLASSIFIERS: list[Classifier] = []

# The packages that an app was made for, each app's own.
APPS: set[str] = set()

# The classes that have a trait. Append-only too.
TRAITED: list[Recorded] = []

# The methods that a decorator is on, and the types of what becomes of them: a command,
# an endpoint. ``marks.py`` says more.
MARKED: list[Recorded] = []
KINDS: set[type] = set()


@overload
def provide(made: T, /) -> T: ...
@overload
def provide(
    *, symbol: Any = None, lifetime: str = ..., by: Any = None, ttl: float = ...
) -> Callable[[T], T]: ...
def provide(
    made: Any = None,
    /,
    *,
    symbol: Any = None,
    lifetime: str = SINGLETON,
    by: Any = None,
    ttl: float = math.inf,
) -> Any:
    """Registers a class, or a function that makes something, with every container.

    It stands for the class, or for what the function's return type names. ``symbol``
    says it when that can't. What it makes is shared by all who ask for it, and the
    container ends none of it: what has to be closed is closed by the app, in a command
    or a hook that needs it. A ``session`` is kept for each value of ``by``, until it
    goes unused for ``ttl`` seconds.

    A ``transient`` is made for one call, such as a request. It can ``yield``, with an
    ``Iterator`` as its return type: what is before that opens it, and what is after
    closes it when the call ends. A class that is an async context manager is entered
    for the call.
    """
    if lifetime not in (SINGLETON, SESSION, TRANSIENT):
        raise ValueError(f"no lifetime is called {lifetime!r}")
    if lifetime == SESSION and by is None:
        raise TypeError("a session needs by=, the type that it is kept for")
    if lifetime != SESSION and (by is not None or ttl != math.inf):
        raise TypeError(f"only a session takes by= and ttl=, and not a {lifetime}")

    def record(made: Any) -> Any:
        if _in_a_class_body(made):
            return _Method(made, (symbol, lifetime, by, ttl))
        _check(made, "@provide")
        if lifetime != TRANSIENT and yields(made):
            raise TypeError(shared_and_yields(made))
        CLASSIFIERS.append(Classifier(made, symbol, lifetime, by, ttl))
        return made

    return record if made is None else record(made)


@overload
def wrap(made: T, /) -> T: ...
@overload
def wrap(*, symbol: Any = None) -> Callable[[T], T]: ...
def wrap(made: Any = None, /, *, symbol: Any = None) -> Any:
    """Registers a function, or a class, that adds to what a symbol stands for.

    What it gives says the symbol, as with ``provide``, and a class says it by
    ``symbol``. Its parameter of that symbol gets the one below, whoever registered it,
    and everyone else gets what this gives (RULE-36). It lives as long as the one below.
    A module's go inside the app's. Within a layer the files
    go by name, and in a file each goes around those that are written before it.
    """

    def record(made: T) -> T:
        if inspect.isclass(made) and symbol is None:
            name = name_of(made)
            raise TypeError(
                f"{name} doesn't say what it wraps: decorate it with @wrap(symbol=...)"
            )
        _check(made, "@wrap")
        CLASSIFIERS.append(Classifier(made, symbol, wraps=True))
        return made

    return record if made is None else record(made)


def yields(factory: Any) -> bool:
    """Whether ``factory`` waits at a ``yield`` for somebody to come back to it."""
    inner = inspect.unwrap(factory)
    return inspect.isgeneratorfunction(inner) or inspect.isasyncgenfunction(inner)


def shared_and_yields(factory: Any) -> str:
    """What is wrong with that, when what it makes is kept for all."""
    return (
        f"{place_of(factory)} yields, and what it makes is shared by all who ask for "
        "it, so nobody knows when to go on after the yield. Return it, and close it "
        "in a command or a hook of the app that needs it. What is made for one call, "
        'with lifetime="transient", can yield'
    )


def _in_a_class_body(made: Any) -> bool:
    """Whether ``made`` is a method whose class isn't there yet."""
    within = getattr(made, "__qualname__", "").rpartition(".")[0]
    if not within or within.endswith("<locals>"):
        return False
    if inspect.isclass(made) or inspect.ismethod(made):
        return False
    found: Any = sys.modules.get(made.__module__)
    for part in made.__qualname__.split("."):
        found = getattr(found, part, None)
    return found is not made


_PROVIDES = "__kubed_provides__"  # on a method of a module: what @provide was given


class _Method:
    """A method with ``@provide``, until its class is there to say whether it can be."""

    def __init__(
        self,
        function: Any,
        how: tuple[Any, ...],
        also: Callable[[Any], tuple[Any, Recipe]] | None = None,
    ) -> None:
        """``also`` gives one more thing to register, out of what makes this one."""
        self.function, self.how = function, (how, also)
        if how[1] != TRANSIENT and yields(function):
            raise TypeError(shared_and_yields(function))

    def __set_name__(self, owner: type, name: str) -> None:
        if not getattr(owner, "__kubed_module__", False):
            raise TypeError(
                f"{name_of(self.function)} has @provide, and {name_of(owner)} is no "
                "KubedModule: only a module's methods make things. Use a function"
            )
        setattr(self.function, _PROVIDES, self.how)
        setattr(owner, name, self.function)


def provided_by(module: Any) -> Iterator[tuple[Any, Recipe]]:
    """What the methods of ``module`` make. One that is written over another in a base
    makes that too."""
    cls = type(module)
    for name in dict.fromkeys(name for base in cls.__mro__ for name in vars(base)):
        marks = (getattr(vars(b).get(name), _PROVIDES, None) for b in cls.__mro__)
        if how := next(filter(None, marks), None):
            how, also = how
            made = Classifier(getattr(module, name), *how)
            try:
                made.read()
            except TypeError as error:
                raise TypeError(f"{name} of {name_of(cls)}: {error}") from error
            assert made.recipe is not None
            yield made.symbol, made.recipe
            if also is not None:
                yield also(made.recipe.factory)


class Brought(Classifier):
    """What a module gave one container while it was loaded into it."""

    def __init__(self, symbol: Any, recipe: Recipe, module: type) -> None:
        super().__init__(recipe.factory, symbol)
        self.symbol, self.recipe, self.module = symbol, recipe, module
        self.file = module.__module__
        self._load = load_of(self.file)


def _check(made: Any, decorator: str) -> None:
    if not callable(made) or not hasattr(made, "__qualname__"):
        raise TypeError(f"{decorator} takes a class or a function, not {made!r}")
    if "<locals>" in made.__qualname__:
        # It would stay registered for every container, each time the function runs.
        instead = ": use container.register(...) for it"
        raise TypeError(
            f"{made.__qualname__} is defined inside a function, and {decorator} is for "
            "what a file defines" + (instead if decorator == "@provide" else "")
        )
    if inspect.isclass(made):
        found = vars(sys.modules.get(made.__module__, object)).get(made.__qualname__)
        if found is made:  # a decorator runs before its class has that name
            name = name_of(made)
            raise TypeError(
                f"{decorator} goes where {name} is defined: to register a type from "
                "somewhere else, decorate a function that returns it, or give "
                f"{decorator}(symbol={name})"
            )
