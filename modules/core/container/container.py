"""The container: recipes keyed by type, built on first use, kept for their lifetime.

A recipe is a factory and a lifetime. A factory's parameters annotated with a
registered type are built first and passed in, one that may be ``None`` too; any other
parameter must have a default. A class that nothing registers is built too, as a
singleton, when that is safe: ``plain.py`` says when. A factory may be sync or async.
Three lifetimes, longest first:

- **singleton:** once per container, and kept;
- **session:** once per value of its ``by`` key, kept until the value goes unused
  for ``ttl`` seconds or is ended;
- **transient:** once per call, kept until the call ends.

A longer lifetime never depends on a shorter one, so a singleton that asks for a
session or a transient is refused when it is built.

The container makes things and holds them, and ends none of them: a client that has to
be closed is closed by the app's own code, which has it injected as anybody has. What is
for one call is another matter, since that has an end: a transient that is an async
context manager is entered for the call and left with it.

What ``@provide`` registers is in the one registry of the process, for every container.
What is registered on a container is that container's own and comes before all of it.

What is kept for more than one asker, a singleton or a session, is built in a task of
its own (RULE-38).

``tell`` calls the hooks of a moment: ``hooks.py`` says which, and in what order.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import threading
import typing
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    nullcontext,
    suppress,
)
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

from ..errors import Missing, Miswired, known
from ..leaving import uncancelled
from ..registry import registry
from ..registry.annotations import _parameters, is_kit, takes_the_rest
from ..registry.changes import Change
from ..registry.hooks import Hook, check_called_once, check_moment
from ..registry.inputs import Arguments, input_of, inputs_of
from ..registry.module import BRINGING
from ..registry.registry import shared_and_yields, yields
from ..registry.symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Label,
    Recipe,
    all_of,
    is_asked,
    label_of,
    name_of,
    need_of,
    place_of,
    symbol_of,
    type_of,
)
from ..registry.traits import has_trait, make, trait_of
from ..run import of_the_app
from ..waiting import never_awaited
from .all import get_all, get_all_now, shortest, why_not_all
from .changes import being_built
from .each import NoSuchName, One, all_names, settings_of
from .hooks import Found, Hooks
from .meanings import Meaning, Meanings
from .plain import may_be_missing
from .strict import Strict

if TYPE_CHECKING:
    from typing_extensions import TypeForm

    from .needs import Needs
    from .records import Record

T = TypeVar("T")

_RANK = {TRANSIENT: 0, SESSION: 1, SINGLETON: 2}


class _Keeper:
    """What is kept together: a container's singletons, or the sessions of one value."""

    def __init__(self, name: str, meanings: Meanings) -> None:
        self.kind = name  # as messages call it
        self.meanings = meanings
        self.built: dict[Any, Any] = {}
        self.building: dict[Any, _Kept] = {}


class _Session(_Keeper):
    """Every session built for one value of one ``by`` key, ended together."""

    def __init__(self, meanings: Meanings) -> None:
        super().__init__("session", meanings)
        self.ttl = math.inf
        self.used = monotonic()
        self.calls: set[int] = set()  # that use it now, so that it doesn't expire

    def used_in(self, call: _Call) -> None:
        """Kept until ``call`` ends, however long that takes."""
        if id(call) not in self.calls and not call.ended:
            self.calls.add(id(call))
            call.stack.callback(self._left, id(call))

    def _left(self, call: int) -> None:
        self.calls.discard(call)
        self.used = monotonic()


def _mark(error: Exception, name: str, *, shared: bool) -> None:
    """Says once what was being built, on the error that every asker gets. A session
    can be one requester's, so there it is a note alone, and no ``building``, by which
    an edge knows that the error isn't about who asked (RULE-60)."""
    if shared and (foreseen := known(error)):
        for each in foreseen:
            each.building = each.building or name
        return
    note = f"While building {name}"
    if note not in getattr(error, "__notes__", ()):
        with suppress(Exception):  # a frozen dataclass takes no note
            error.add_note(note)
            if shared and not hasattr(error, "building"):
                error.building = name  # type: ignore[attr-defined]


class _Kept:
    """One thing that is kept, and the task that builds it (RULE-38).

    The task is asyncio's own, as nothing runs a container on trio. Its context has
    ``_BUILD`` and none of the asker's variables, so a loop that is started in it
    doesn't go on as that asker.
    """

    def __init__(
        self, keeper: _Keeper, meaning: Meaning, kwargs: dict[str, Any]
    ) -> None:
        self.keeper = keeper
        self.meaning = meaning
        self.key = meaning.symbol
        self.ready: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        # What its factory waits for by itself, and the path it asked by.
        self.waits: tuple[_Kept, tuple[Any, ...]] | None = None
        keeper.building[self.key] = self
        context = of_the_app()
        context.run(_BUILD.set, self)
        running = self._run(meaning.recipe.factory, kwargs)
        self.task = asyncio.create_task(running, context=context)
        self.task.add_done_callback(self._ended)

    async def _run(self, factory: Any, kwargs: dict[str, Any]) -> None:
        try:
            await self._lives(factory, kwargs)
        except (SystemExit, KeyboardInterrupt) as leaving:  # see ``held``
            del self.keeper.building[self.key]
            self.ready.set_exception(leaving)
            self.ready.exception()  # asyncio logs one that nobody reads
        except Exception as error:
            if not self.ready.done():
                shared = isinstance(self.keeper, Container)
                _mark(error, name_of(self.key), shared=shared)
            raise

    async def _lives(self, factory: Any, kwargs: dict[str, Any]) -> None:
        self._keep(await _made(factory, kwargs))

    def _keep(self, value: Any) -> None:
        del self.keeper.building[self.key]
        self.keeper.meanings.built[self.key] = self.meaning
        _bind(value, self.keeper)
        # A thread in build_now may have been first: everyone gets that one (RULE-5).
        self.ready.set_result(self.keeper.built.setdefault(self.key, value))

    def _ended(self, task: asyncio.Task[None]) -> None:
        if self.ready.done():
            return
        del self.keeper.building[self.key]
        if task.cancelled():  # its loop is ending, or its factory raised this
            self.ready.cancel()
            return
        self.ready.set_exception(typing.cast(BaseException, task.exception()))
        self.ready.exception()  # asyncio logs one that nobody reads

    async def result(self, path: tuple[Any, ...]) -> Any:
        """What the build gives; whoever stops waiting doesn't end it (RULE-39)."""
        asking = _BUILD.get()
        if asking is not None and asking.task is asyncio.current_task():
            # A factory that asks by itself, so this build waits for that one.
            steps, last = [asking.key, *path], self
            while last is not asking and last.waits is not None:
                last, further = last.waits
                steps += further
            if last is asking:
                raise _cycle(steps)
            asking.waits = (self, path)
        else:
            asking = None
        try:
            await asyncio.wait([self.ready])
        finally:
            if asking is not None:
                asking.waits = None
        return self.ready.result()


@dataclass
class _Call:
    """One call's transients, and the stack their context managers exit on."""

    container: Container
    built: dict[Any, Any] = field(default_factory=dict)
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    ended: bool = False  # a task that it left running still has it

    def __post_init__(self) -> None:
        self.stack.callback(setattr, self, "ended", True)


_CALL: ContextVar[_Call | None] = ContextVar("kubed_core_call", default=None)

# The build that a task of the container's runs. It tells a factory that asks for
# something by itself that this one waits for it, where both would wait forever.
_BUILD: ContextVar[_Kept | None] = ContextVar("kubed_core_build", default=None)


def _cycle(steps: Iterable[Any]) -> Miswired:
    return Miswired(" -> ".join(name_of(k) for k in steps) + " is a cycle")


def _has_to_wait(said: str) -> Missing:
    error = Missing(said)
    error.waits = True
    return error


_LOOP = "{} needs the event loop to build: it can't be built before serving"


def _needs_the_loop(factory: Any, lifetime: str) -> bool:
    """Whether ``factory`` is async, or gives something to enter for a call. What has to
    look up its settings first is too."""
    if isinstance(factory, One):
        return True
    if inspect.iscoroutinefunction(factory) or inspect.isasyncgenfunction(factory):
        return True
    opens = inspect.isclass(factory) and hasattr(factory, "__aenter__")
    return opens and lifetime == TRANSIENT


def _may_be_none(factory: Any, name: str) -> bool:
    parameters = {each.name: each for each in _parameters(factory)}
    return need_of(parameters[name].annotation)[1]


class _Giving:
    """Gives a value that a module brought, and says whose it is."""

    def __init__(self, value: Any, module: type) -> None:
        self.value = value
        self.__module__, self.__qualname__ = module.__module__, module.__qualname__
        self.__firstlineno__ = getattr(module, "__firstlineno__", None)

    def __call__(self) -> Any:
        return self.value


def _bind(thing: Any, keeper: _Keeper) -> None:
    """Says to ``thing`` which container has it, if it asks for that."""
    if isinstance(keeper, Container) and hasattr(type(thing), "__kubed_bind__"):
        thing.__kubed_bind__(keeper)


async def _made(factory: Any, kwargs: dict[str, Any]) -> Any:
    made = make(factory, kwargs)
    return await made if inspect.isawaitable(made) else made


class Container(_Keeper):
    def __init__(
        self,
        *,
        name: str = "container",
        app: str | None = None,
        hints: Mapping[str, str] | None = None,
        resolver: str = "resolve()",
    ) -> None:
        """``app`` is the app's package: what comes from it, or from ``__main__``,
        replaces a module's. ``name`` and ``resolver`` are what messages call this
        container and its owner's way in from outside a call. ``hints`` is what an
        unregistered key's ``LookupError`` adds, keyed by "module.qualname", so that
        nothing is imported for the types it names."""
        super().__init__(name, Meanings(app))
        self.hints = dict(hints or {})
        self.resolver = resolver
        self.recipes = self.meanings.recipes
        self.values = self.meanings.values
        self.overrides = self.meanings.overrides
        self.sessions: dict[tuple[Any, Any], _Session] = {}
        self.hooks = Hooks(self.meanings)
        self.locks: dict[Any, threading.RLock] = {}  # build_now's, one for each key
        self.making: dict[Any, None] = {}  # what build_now calls a factory for

    def register(self, key: Any, recipe: Recipe) -> None:
        """This container's own, before what any file registers. An error once ``key``
        is built (RULE-35)."""
        symbol = self.meanings.itself(symbol_of(key))
        self._check_kept(recipe)
        if self.meanings.bring(symbol, recipe):
            return
        kept = self.building.get(symbol)
        was = kept.meaning if kept else self.meanings.built.get(symbol)
        # A plain class can be built already, as this.
        if was is None or was.symbol != symbol or was.steps[0] != recipe:
            self._replaceable(symbol)
        self.values.pop(symbol, None)
        self.recipes[symbol] = recipe
        self.meanings.changed()

    def provide(self, key: Any, value: Any) -> None:
        """``key`` resolves to ``value``, which its caller has made."""
        symbol = self.meanings.itself(symbol_of(key))
        if (module := BRINGING.get()) is not None:
            self.meanings.bring(symbol, Recipe(_Giving(value, module), SINGLETON))
            return
        symbol = self._replaceable(symbol)
        if (owner := self.meanings.giver_of(symbol)) is not None:
            value = owner.kept(symbol, value)
        self.recipes.pop(symbol, None)
        self.values[symbol] = value
        _bind(value, self)
        self.meanings.changed()

    def _replaceable(self, key: Any) -> Any:
        symbol = symbol_of(key)
        if symbol in self.building:
            raise being_built(symbol)
        self.meanings.refuse_late(symbol)
        return symbol

    def remove(self, kind: Any, label: str | None = None) -> None:
        """Has nothing provide ``kind``, or the one of it with ``label``, in this
        container. That is for all that is there and for what a module brings later.
        What is registered here afterwards counts. An error once it is built
        (RULE-35)."""
        self._change(Change.removes(kind, label, own=True))

    def move(self, kind: Any, old: str | None, new: str | None) -> None:
        """Gives what has the label ``old`` the label ``new`` in this container, and
        replaces what has that. Whoever asks by the old one gets the very same thing.
        ``None`` is no label. An error once either is built (RULE-35)."""
        self._change(Change.moves(kind, old, new, own=True))

    def _change(self, change: Change) -> None:
        keepers = (self, *self.sessions.values())
        building = [key for each in keepers for key in each.building]
        self.meanings.changes.do(change, building)

    def set_default(self, key: Any, label: str) -> None:
        """The type ``key`` alone means the one with ``label``, when several have a
        label and none is without (RULE-26)."""
        self.meanings.set_default(key, label)

    def knows(self, key: Any, asker: Any = None) -> bool:
        """Whether ``key`` is there for ``asker``, the function or class that needs it:
        something provides its type, or it is a class that can be built as it is. With
        no ``asker``, the app asks."""
        key = symbol_of(key)
        return self.meanings.knows(key) or self.meanings.plain(key, asker) is not None

    def lifetime_of(self, key: Any) -> str | None:
        """The lifetime ``key`` is built with, or None for a value or an override."""
        if key in self.overrides:
            return None
        symbol = symbol_of(key)
        meaning = self.meanings.of(symbol) or self.meanings.plain(symbol, None)
        if meaning is None:
            if (kind := all_of(symbol)) is not None:
                return shortest(self, kind)[0]
            wanted, optional = need_of(key)
            return self.lifetime_of(wanted) if optional else None
        if meaning.symbol in self.overrides:
            return None
        return meaning.recipe.lifetime if meaning.recipe else None

    def _missing(self, key: Any, asker: Any = None) -> Missing:
        bare, owner = type_of(key), self.meanings.giver_of(key)
        if owner is not None and (why := owner.why_not(bare)):
            who = "the app" if asker is None else name_of(asker)
            return Missing(f"{why}. {who} asks for it")
        hint = self.hints.get(f"{getattr(bare, '__module__', '')}.{name_of(bare)}")
        return Missing(
            f"{name_of(key)} is not registered with this {self.kind}"
            + self._why_not(key, asker, hint)
        )

    def _why_not(self, key: Any, asker: Any, hint: str | None = None) -> str:
        """Why nothing gives ``key``, to add to an error."""
        meanings, changes = self.meanings, self.meanings.changes
        said, below = changes.why(key), meanings.nothing_below(key)
        if changes.removed(key):  # and nothing that is loaded or mended gives it
            return said + below
        if hint:
            said += f": {hint}"
        elif why := meanings.why_not(key, asker):
            said += f". {name_of(key)} isn't built by itself: {why}"
        said += meanings.only_itself(type_of(key))
        return said + below + meanings.unreadable() + meanings.left_out(key)

    async def get(self, kind: TypeForm[T], label: str | None = None) -> T:
        """The thing of type ``kind``, and of several the one with ``label``. It is
        built if nobody has asked for it before.

        This is for what runs things, and for a name that is known only then. Whatever
        is run says what it needs in its parameters.
        """
        key: Any = kind if label is None else Annotated[kind, Label(label)]
        building = _BUILD.get()
        asker = building.meaning.recipe.factory if building else None
        if is_asked(key) and label_of(key) is not None:
            self.meanings.check(key, asker)
        return await self.resolve(key, (), asker)

    def names(self, kind: Any) -> list[str]:
        """The labels that there are of ``kind``. Loads and reads nothing, so those that
        an ``@each`` lists aren't among them: ``all_names`` has those too."""
        if kind is Hook:
            return [*self.hooks.names(self._there())]
        return self.meanings.labels(kind)

    async def all_names(self, kind: Any) -> list[str]:
        """The labels that there are of ``kind``, with those of every ``@each``, whose
        settings are read for it. None of what they are for is built."""
        return await all_names(self, kind)

    async def get_all(self, kind: TypeForm[T]) -> dict[str, T]:
        """All things of type ``kind`` by label, and the one without a label under
        ``""``. Each that nobody has asked for before is built, one after another, and
        the first that fails ends it. Empty when there is none.

        What ``get`` gives for the type and a label is what is here. So a class that
        ``@provide`` has under itself isn't among those of its interface. Whoever is
        run needs them all by ``redis: dict[str, Redis]``.
        """
        return await get_all(self, kind)

    def records(self, kind: type[T], *, use: bool = False) -> list[Record[T]]:
        """Everything that a library recorded of its type ``kind``: each ``label`` as it
        is now, the ``thing``, and whether it is the app's. What one of them needs isn't
        built. They come as ``names`` has them.

        This is to look at them. Whoever goes on with them says ``use=True``, and to
        remove or move one of them afterwards is an error (RULE-35).
        """
        from .records import records

        return records(self, kind, use)

    async def having(self, trait: type[T]) -> list[T]:
        """The ``trait`` of each shared thing that has it, built if nobody has asked for
        it before. What is made for one call or one session isn't among them.

        This is for what works on a trait and knows none of the classes.
        """
        having = self.meanings.having(trait)
        things: dict[Any, Any] = {}
        for symbol in sorted(having, key=having.__getitem__, reverse=True):
            # What is registered may give a class that would be built by itself too.
            built = {type(each) for each in things.values()}
            if having[symbol] or symbol not in built:
                things[symbol] = await self.resolve(symbol, (), type_of(symbol))
        found = {id(things[each]): things[each] for each in having if each in things}
        # What stands for one of them may not have the trait.
        return [trait_of(t, trait) for t in found.values() if has_trait(type(t), trait)]

    def restrict(
        self,
        kind: type,
        *,
        modules: bool = True,
        implies: Callable[[str], Any] | None = None,
    ) -> None:
        """Has things of type ``kind`` count only when they are the app's or the core's,
        and with ``modules`` those of a module that is loaded too. Of another type, what
        belongs to no module counts once it is imported. ``implies(prefix)`` classifies
        what is there because labels begin with that word."""
        self.meanings.strict[kind] = Strict(modules, implies)
        self.meanings.changed()

    async def resolve(
        self, key: Any, path: tuple[Any, ...] = (), asker: Any = None
    ) -> Any:
        """``key``, built with what it needs. ``asker`` is the function or class whose
        signature names it, and with none it is the app: a class that nothing registers
        is built only for its own package (RULE-32)."""
        key = symbol_of(key)
        if key in self.overrides:
            return self.overrides[key]
        meaning = self.meanings.of(key)
        if meaning is None:
            meaning = self.meanings.plain(key, asker)
        if meaning is None:
            if (kind := all_of(key)) is not None:
                return await get_all(self, kind, path, asker)
            wanted, optional = need_of(key)
            if not optional:
                raise self._missing(key, asker)
            if not self.meanings.has(wanted):
                return None
            try:
                return await self.resolve(wanted, path)
            except NoSuchName as error:
                if error.symbol != wanted:
                    raise
                return None
        symbol = meaning.symbol
        if symbol in self.overrides:
            return self.overrides[symbol]
        if symbol in self.built and self.meanings.built.get(key) is meaning:
            return self.built[symbol]  # as _once would, without a coroutine for it
        if meaning.recipe is None:
            return self.values[symbol]
        if symbol in path:
            raise _cycle((*path, symbol))
        try:
            value = await self._resolved(meaning, (*path, symbol))
        except NoSuchName as error:
            if error.symbol != symbol or error.instead is None:
                raise
            # It was moved, and nothing else has its name by now.
            return await self.resolve(error.instead, path, asker)
        self.meanings.handed_out(key, meaning)
        return value

    async def _resolved(self, meaning: Meaning, path: tuple[Any, ...]) -> Any:
        key, recipe = meaning.symbol, meaning.recipe
        if recipe.lifetime == SINGLETON:
            return await self._once(self, meaning, path)
        if recipe.lifetime == SESSION:
            return await self._session(meaning, path)
        call = _CALL.get()
        if call is None or call.container is not self:  # no call: nothing to share
            return await self._build(meaning, path, None)
        if call.ended:
            raise Miswired(
                f"{name_of(key)} is for one call, and the one that this task was "
                "started in has ended. Give the task one of its own: async with "
                "container.in_call()"
            )
        if key not in call.built:  # one call resolves its parameters one at a time
            call.built[key] = await self._build(meaning, path, call)
        return call.built[key]

    async def _once(self, keeper: _Keeper, meaning: Meaning, path) -> Any:
        """Built once into ``keeper``, however many ask for it at once (RULE-39).

        Each asker resolves what it needs, and the build starts when that is there. So
        no build waits for one that its factory's signature names, and whoever asks for
        a loop finds it in their own path (RULE-3).
        """
        key = meaning.symbol
        if key in keeper.built:
            return keeper.built[key]
        if key not in keeper.building:
            self._check_kept(meaning.recipe)
            kwargs = await self._needs(meaning, path)
            if key not in keeper.built and key not in keeper.building:
                _Kept(keeper, meaning, kwargs)
        if key in keeper.built:
            return keeper.built[key]
        kept = keeper.building[key]
        if not self.meanings.goes_on(kept.meaning, meaning):
            raise being_built(key)
        return await kept.result(path)

    async def _session(self, meaning: Meaning, path: tuple[Any, ...]) -> Any:
        recipe = meaning.recipe
        if not self.meanings.knows(symbol_of(recipe.by)):
            # Never a class that is built by itself: all would share the one session.
            raise self._missing(recipe.by)
        slot = (recipe.by, await self.resolve(recipe.by, path))
        now = monotonic()
        stale = [
            s
            for s, open_ in self.sessions.items()
            if now - open_.used > open_.ttl and not (open_.building or open_.calls)
        ]
        if stale:
            await self._end(stale)
        session = self.sessions.setdefault(slot, self._new_session())
        session.used, session.ttl = now, min(session.ttl, recipe.ttl)
        call = _CALL.get()
        if call is not None and call.container is self:
            session.used_in(call)
        return await self._once(session, meaning, path)

    def _new_session(self) -> _Session:
        return _Session(self.meanings)

    def _check_kept(self, recipe: Recipe) -> None:
        """An error for a factory that waits for somebody to come back to it."""
        if recipe.lifetime != TRANSIENT and yields(recipe.factory):
            raise Miswired(shared_and_yields(recipe.factory))

    async def _build(self, meaning: Meaning, path, call: _Call | None) -> Any:
        """A transient, in its caller's task and context."""
        kwargs = await self._needs(meaning, path)
        built = await _made(meaning.recipe.factory, kwargs)
        if not isinstance(built, AbstractAsyncContextManager):
            return built
        if call is None:
            raise Miswired(
                f"{name_of(meaning.symbol)} is opened for one call and closed with it, "
                "and there is none here: async with container.in_call()"
            )
        return await call.stack.enter_async_context(built)

    async def _needs(self, meaning: Meaning, path) -> dict[str, Any]:
        key, recipe = meaning.symbol, meaning.recipe
        factory, given = recipe.factory, None
        if isinstance(factory, One):
            given = await settings_of(self, factory, path)
            factory = factory.pattern.factory
        return await self._arguments(
            factory,
            path,
            lambda wanted: self._check_order(key, recipe, wanted),
            meaning,
            given=given,
        )

    async def _arguments(
        self,
        factory: Any,
        path,
        check=None,
        meaning: Meaning | None = None,
        told: Any = None,
        given: Mapping[str, Any] | None = None,
        who: str = "",
    ) -> dict[str, Any]:
        """``factory``'s needs, resolved; any other parameter must have a default. A
        hook's own parameter gets ``told``, the moment. What is ``given`` by name is
        nothing to resolve."""
        kwargs = dict(given or {})
        for name, wanted in self._asked(factory, meaning, told, kwargs):
            if wanted is told and told is not None:
                kwargs[name] = told
            elif wanted is registry.THE_CONTAINER:
                kwargs[name] = self
            elif wanted is None:
                kwargs[name] = None
            elif isinstance(wanted, Meaning):
                kwargs[name] = await self._below(wanted, path)
            elif is_kit(wanted):  # part of what ``factory`` needs, so ``check`` is its
                kwargs[name] = wanted(**await self._arguments(wanted, path, check))
            else:
                if check is not None:
                    check(wanted)
                try:
                    kwargs[name] = await self.resolve(wanted, path, factory)
                except NoSuchName as error:
                    if error.symbol != wanted or not _may_be_none(factory, name):
                        raise
                    kwargs[name] = None
                if kwargs[name] is None and not _may_be_none(factory, name):
                    self._check_there(factory, wanted)
        # After the needs, so that the class of a command has taken its flags already.
        inputs = [each for each in inputs_of(factory) if each.name not in kwargs]
        if inputs:
            line = self.values.get(Arguments) or Arguments()
            kwargs |= line.take(who or name_of(factory), inputs)
        return kwargs

    def _check_there(self, factory: Any, wanted: Any) -> None:
        """An error when what fills an interface has nothing to give, as a function that
        can also give None."""
        if inspect.isabstract(type_of(wanted)):
            raise Missing(f"{name_of(factory)} {self.meanings.gives_none(wanted)}")

    async def _below(self, below: Meaning, path: tuple[Any, ...]) -> Any:
        """What a wrapper is handed, which nobody else is (RULE-36)."""
        if below.recipe is None:
            return self.values[below.symbol]
        return await self._resolved(below, (*path, below.symbol))

    def _asked(
        self,
        factory: Any,
        meaning: Meaning | None,
        told: Any = None,
        given: Mapping[str, Any] | None = None,
    ) -> Iterator[tuple[str, Any]]:
        """The parameters of ``factory`` that are ours to fill, each with the symbol to
        fill it with, or None for one that may be ``None`` and that nothing fills. A
        wrapper's own is with the meaning of the one below, and a hook's with what it is
        ``told``."""
        # A list: what is resolved is added to what is given.
        parameters = [p for p in _parameters(factory) if p.name not in (given or ())]
        below = meaning.below if meaning else None
        if below and all(need_of(p.annotation)[0] != meaning.wraps for p in parameters):
            name = name_of(meaning.wraps)
            raise Miswired(
                f"{place_of(factory)} wraps {name}, and no parameter of it asks for "
                f"{name}: it has to be handed the one below"
            )
        for parameter in parameters:
            if parameter.annotation is registry.THE_CONTAINER:
                yield parameter.name, registry.THE_CONTAINER
                continue
            if is_kit(parameter.annotation):
                yield parameter.name, parameter.annotation
                continue
            if input_of(parameter) is not None:
                continue  # it has a default, or this wouldn't be reached
            wanted, optional = need_of(parameter.annotation)
            if told is not None and wanted is type(told):
                yield parameter.name, told
                continue
            if below and wanted == meaning.wraps:
                yield parameter.name, below
                continue
            need = self.meanings.need(parameter, factory)
            if need is not None:
                if is_asked(wanted):
                    self.meanings.check(parameter.annotation, factory)
                yield parameter.name, need
            elif parameter.default is parameter.empty:
                if optional:
                    yield parameter.name, None
                elif may_be_missing(all_of(wanted)):  # and there is none
                    yield parameter.name, wanted
                elif not takes_the_rest(parameter):
                    raise Miswired(
                        f"{name_of(factory)} needs {parameter.name!r}, "
                        "which has no registered type and no default"
                        + self._why_not(wanted, factory)
                        + why_not_all(self, wanted, factory)
                    )

    def build_now(self, factory: Any, path: tuple[Any, ...] = ()) -> Any:
        """``factory`` called with its registered-type parameters, with no event loop.

        For code that is not async, such as adding a module. What a parameter needs
        must be a value, an override, a singleton already built, or a sync factory;
        anything else is a ``LookupError`` that says so,
        and an async factory is refused without being called. A singleton that a
        ``resolve`` is building is refused too, so it is never built twice.
        """
        return make(factory, self._arguments_now(factory, path))

    def _arguments_now(
        self, factory: Any, path: tuple[Any, ...], meaning: Meaning | None = None
    ) -> dict[str, Any]:
        kwargs = {}
        for name, wanted in self._asked(factory, meaning):
            if wanted is None:
                kwargs[name] = None
            elif wanted is registry.THE_CONTAINER:
                kwargs[name] = self
            elif is_kit(wanted):
                kwargs[name] = wanted(**self._arguments_now(wanted, path))
            elif not isinstance(wanted, Meaning):
                kwargs[name] = self._now(wanted, path, factory)
            elif wanted.recipe is None:
                kwargs[name] = self.values[wanted.symbol]
            else:
                kwargs[name] = self._resolved_now(wanted, path)
        return kwargs

    def _now(self, key: Any, path: tuple[Any, ...], asker: Any) -> Any:
        if key in self.overrides:
            return self.overrides[key]
        meaning = self.meanings.of(key) or self.meanings.plain(key, asker)
        if meaning is None:
            if (kind := all_of(key)) is not None:
                return get_all_now(self, kind, path, asker)
            raise self._missing(key, asker)
        symbol, recipe = meaning.symbol, meaning.recipe
        if symbol in self.overrides:
            return self.overrides[symbol]
        if recipe is None:
            return self.values[symbol]
        value = self._resolved_now(meaning, path)
        self.meanings.handed_out(key, meaning)
        return value

    def _resolved_now(self, meaning: Meaning, path: tuple[Any, ...]) -> Any:
        key, recipe = meaning.symbol, meaning.recipe
        if key in self.built:
            return self.built[key]
        if key in path:
            raise _cycle((*path, key))
        if recipe.lifetime == SESSION:
            raise Missing(f"{name_of(key)} is a {SESSION}: it resolves only in a call")
        if key in self.building:
            raise _has_to_wait(
                f"{name_of(key)} is being built: it can't be built twice"
            )
        if _needs_the_loop(recipe.factory, recipe.lifetime):
            raise _has_to_wait(_LOOP.format(name_of(key)))
        kwargs = self._arguments_now(recipe.factory, (*path, key), meaning)
        if recipe.lifetime != SINGLETON:
            made = self._made_now(key, make(recipe.factory, kwargs))
            if isinstance(made, AbstractAsyncContextManager):
                raise _has_to_wait(_LOOP.format(name_of(key)))
            return made
        # Its needs are there by now, so two threads never wait for each other's.
        with self.locks.setdefault(key, threading.RLock()):
            if key in self.built:
                return self.built[key]
            if key in self.making:  # by this thread, as it has the lock
                steps = list(self.making)
                raise _cycle((*steps[steps.index(key) :], *path, key))
            self.making[key] = None
            # A context of its own, as a task of its own has (RULE-38).
            try:
                made = of_the_app().run(lambda: make(recipe.factory, kwargs))
            except Exception as error:
                _mark(error, name_of(key), shared=True)
                raise
            finally:
                del self.making[key]
            made = self.built.setdefault(key, self._made_now(key, made))
            _bind(made, self)
            return made

    def _made_now(self, key: Any, made: Any) -> Any:
        """``made``, refused when it has to be awaited."""
        if inspect.iscoroutine(made):
            made.close()  # never awaited: say so by closing it, not by a warning
        if inspect.isawaitable(made):
            raise _has_to_wait(_LOOP.format(name_of(key)))
        return made

    async def resolve_outside_call(self, key: Any) -> Any:
        """``key`` for code outside any call: only what is kept for good."""
        lifetime = self.lifetime_of(key)
        if lifetime in (TRANSIENT, SESSION):
            raise Missing(
                f"{name_of(key)} is a {lifetime}: {self.resolver} outside a call "
                "resolves only what lives until shutdown"
            )
        return await self.resolve(key)

    async def call(self, fn: Any, /, **given: Any) -> Any:
        """``fn`` called as a factory is: its registered-type parameters resolved, but
        for what is ``given``."""
        needs = await self._arguments(fn, (), self._refuse_session, given=given)
        return await _made(fn, needs)

    def _refuse_session(self, wanted: Any) -> None:
        if self.lifetime_of(wanted) == SESSION:  # no request, so no session value
            raise Missing(
                f"{self._named(wanted)} is a {SESSION}: it resolves only inside a call"
            )

    def hook(
        self, moment: type, function: Any, *, when: Callable[[], bool] | None = None
    ) -> None:
        """Has ``function`` called at ``moment`` in this container alone, before what
        ``@hook`` registers for all. With ``when`` it is there only while that is true,
        so that whoever asks first whether there is a hook isn't told of one that has
        nothing to do."""
        check_moment(moment, "container.hook")
        check_called_once(function, "container.hook")
        never_awaited(when, "container.hook: when=")
        self.hooks.add(Hook(moment, function, when=when), BRINGING.get())

    async def tell(self, moment: Any) -> None:
        """Calls every hook of ``moment``'s type, one after another, each with its needs
        filled and ``moment`` among them.

        First come this container's own, then the modules' and then the app's, and the
        other way round for a moment whose class says ``last_first`` (RULE-41). A method
        is called on what is built: whatever is kept here, and the transients of the
        call that tells (RULE-42). All are called, and then the errors come as one
        ``ExceptionGroup``, for whoever tells to decide what they mean (RULE-40).

        When whoever tells is cancelled, that ends it. But for a moment whose class says
        ``to_the_last`` it ends only the hook that runs, and the rest are still called.
        """
        errors: list[BaseException] = []
        cut: asyncio.CancelledError | None = None
        called: dict[tuple[int, str], Found] = {}
        while found := self.hooks.next(moment, self._there(), called):
            called[found.key] = found
            task = asyncio.current_task()
            cancels = task.cancelling() if task else 0
            try:
                await self._tell_one(found.function, moment)
            except asyncio.CancelledError as error:
                if task is None or task.cancelling() > cancels:
                    # Whoever tells is cancelled, and not something in the hook.
                    if not getattr(moment, "to_the_last", False):
                        raise
                    uncancelled()
                    cut = error
                    continue
                cancelled = RuntimeError(f"{place_of(found.function)} was cancelled")
                cancelled.__cause__ = error
                errors.append(cancelled)
            except GeneratorExit:
                raise
            except BaseException as error:  # noqa: BLE001 - the next is called all the same
                error.add_note(f"In the hook {place_of(found.function)}")
                errors.append(error)
        if errors:
            # It is an ExceptionGroup, unless something in it is no Exception.
            raise BaseExceptionGroup(f"hooks of {name_of(type(moment))} failed", errors)
        if cut is not None:
            raise cut

    async def _tell_one(self, function: Any, moment: Any) -> Any:
        call = _CALL.get()
        inside = call is not None and call.container is self
        async with nullcontext() if inside else self.in_call():
            check = None if inside else self._refuse_session
            return await _made(
                function, await self._arguments(function, (), check, told=moment)
            )

    def _there(self) -> list[Any]:
        """All that is built, for its methods that are hooks."""
        call = _CALL.get()
        kept = [self.values, self.overrides, self.built]
        kept += [session.built for session in self.sessions.values()]
        if call is not None and call.container is self:
            kept.append(call.built)
        return [thing for things in kept for thing in things.values()]

    def needs_of(self, fn: Any) -> Needs:
        """The parameters of ``fn`` that this container fills, each with its symbol, for
        a library that hands ``fn`` to another framework. Nothing is built.

            needs = container.needs_of(fn)
            needs.left                          # the parameters that are for its caller
            async with container.in_call():     # one request
                fn(**given, **await needs.fill())
        """
        from .needs import Needs

        return Needs(self, fn)

    @asynccontextmanager
    async def in_call(self, *, join: bool = False) -> AsyncIterator[None]:
        """One call, such as a request: its transients are built once in it, and closed
        when it ends. With ``join`` it is a part of the one that is open already, if
        there is one."""
        call = _CALL.get() if join else None
        if call is not None and call.container is self and not call.ended:
            yield
            return
        call = _Call(self)
        token = _CALL.set(call)
        try:
            async with call.stack:
                yield
        finally:
            _CALL.reset(token)

    def _check_order(self, key: Any, recipe: Recipe, wanted: Any) -> None:
        lifetime = self.lifetime_of(wanted)
        if lifetime is None or wanted == symbol_of(recipe.by):
            return  # a value, an override or the session's own key: none expire
        if _RANK[lifetime] < _RANK[recipe.lifetime]:
            raise Miswired(
                f"{name_of(key)} is a {recipe.lifetime} and cannot depend on "
                f"{self._named(wanted)}, a {lifetime}: a longer lifetime never "
                "depends on a shorter one"
            )

    def _named(self, wanted: Any) -> str:
        """``wanted``, or the one of all those that it asks for that is in the way."""
        kind = all_of(wanted)
        return name_of(wanted if kind is None else shortest(self, kind)[1])

    async def end_session(self, value: Any) -> None:
        """Forgets what was kept for ``value``. Who asks after this has it made anew."""
        await self._end([slot for slot in self.sessions if slot[1] == value])

    async def _end(self, slots: Iterable[Any]) -> None:
        for slot in slots:
            del self.sessions[slot]

    def forget(self, thing: Any) -> bool:
        """Holds ``thing`` no longer, and says whether it was made here. Who asks for it
        next has a new one."""
        symbols = [symbol for symbol, each in self.built.items() if each is thing]
        for symbol in symbols:
            del self.built[symbol]
        return bool(symbols)
