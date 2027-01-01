"""The container: recipes keyed by type, built on first use, kept for their lifetime.

A recipe is a factory and a lifetime. A factory's parameters annotated with a
registered type are built first and passed in, one that may be ``None`` too; any other
parameter must have a default. A class that nothing registers is built too, as a
singleton, when that is safe: ``plain.py`` says when. A factory may be sync or async,
and when what it returns is an async context manager, the container enters it and exits
it at teardown. Three lifetimes, longest first:

- **singleton:** once per container, kept until the container is closed;
- **session:** once per value of its ``by`` key, kept until the value goes unused
  for ``ttl`` seconds or is ended;
- **transient:** once per call, kept until the call ends.

A longer lifetime never depends on a shorter one, so a singleton that asks for a
session or a transient is refused when it is built.

What ``@provide`` registers is in the one registry of the process, for every container.
What is registered on a container is that container's own and comes before all of it.

What is kept for more than one asker, a singleton or a session, is built, held and
closed in a task of its own (RULE-38).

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
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

from ..errors import Missing, Miswired, known
from ..registry import registry
from ..registry.annotations import _parameters, is_kit, takes_the_rest
from ..registry.changes import Change
from ..registry.clients import Client
from ..registry.hooks import Hook, check_called_once, check_moment
from ..registry.inputs import Arguments, input_of, inputs_of
from ..registry.keys import KeyFile
from ..registry.module import BRINGING
from ..registry.symbols import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Label,
    Property,
    Recipe,
    is_asked,
    label_of,
    name_of,
    need_of,
    place_of,
    symbol_of,
    type_of,
)
from ..registry.traits import has_trait, make, trait_of
from .changes import being_built
from .each import NoSuchName, One, all_names, settings_of
from .hooks import Found, Hooks, Stopping
from .limit import limited
from .meanings import Meaning, Meanings
from .strict import Strict

if TYPE_CHECKING:
    from typing_extensions import TypeForm

    from .needs import Needs
    from .records import Record

T = TypeVar("T")

_RANK = {TRANSIENT: 0, SESSION: 1, SINGLETON: 2}


class _Keeper:
    """What is kept together and closed together: a container's singletons, or the
    sessions of one value."""

    def __init__(self, name: str, meanings: Meanings) -> None:
        self.kind = name  # as messages call it
        self.meanings = meanings
        self.built: dict[Any, Any] = {}
        self.building: dict[Any, _Kept] = {}
        self.kept: dict[Any, _Kept] = {}
        self.stack = AsyncExitStack()  # closes in reverse, and goes on when one fails
        self.closing = False

    def _refusal(self, key: Any) -> RuntimeError:
        return RuntimeError(
            f"{name_of(key)} can't be built: the {self.kind} is closing"
        )

    async def _close(self) -> None:
        """Ends the builds under way, then closes what was built, the last built first
        (RULE-45)."""
        self.closing = True
        try:
            if self.building:
                for kept in self.building.values():
                    kept.task.cancel()
                ended = asyncio.wait([kept.ready for kept in self.building.values()])
                await limited(ended, f"what the {self.kind} was building")
        finally:
            await self.stack.aclose()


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
    """One thing that is kept, and the task that builds, holds and closes it (RULE-38).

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
        self.stop = asyncio.Event()
        # What its factory waits for by itself, and the path it asked by.
        self.waits: tuple[_Kept, tuple[Any, ...]] | None = None
        keeper.building[self.key] = self
        context = Context()
        context.run(_BUILD.set, self)
        running = self._run(meaning.recipe.factory, kwargs)
        self.task = asyncio.create_task(running, context=context)
        self.task.add_done_callback(self._ended)

    async def _run(self, factory: Any, kwargs: dict[str, Any]) -> None:
        try:
            await self._lives(factory, kwargs)
        except (SystemExit, KeyboardInterrupt) as leaving:  # see ``held``
            if self.ready.done():
                name = name_of(self.key)
                raise RuntimeError(f"{name} left while it was closed") from leaving
            del self.keeper.building[self.key]
            self.ready.set_exception(leaving)
            self.ready.exception()  # asyncio logs one that nobody reads
        except Exception as error:
            if not self.ready.done():
                shared = isinstance(self.keeper, Container)
                _mark(error, name_of(self.key), shared=shared)
            raise

    async def _lives(self, factory: Any, kwargs: dict[str, Any]) -> None:
        made = await _made(factory, kwargs)
        if isinstance(made, AbstractAsyncContextManager):
            async with made as value:
                self._keep(value)
                try:
                    await self.stop.wait()
                except asyncio.CancelledError as cancelled:
                    if not self.stop.is_set():
                        raise
                    # Whoever closes was cancelled before this went on. That is for the
                    # closing to meet, and not a reason to skip it. Its text is how a
                    # cancel scope of anyio's knows its own.
                    self.task.cancel(*cancelled.args)
        else:
            self._keep(made)

    def _keep(self, value: Any) -> None:
        if self.keeper.closing:  # it was told to end, and was built all the same
            raise self.keeper._refusal(self.key)
        del self.keeper.building[self.key]
        self.keeper.stack.push_async_callback(self.close)
        self.keeper.kept[self.key] = self
        self.keeper.meanings.built[self.key] = self.meaning
        # A thread in build_now may have been first: everyone gets that one (RULE-5).
        self.ready.set_result(self.keeper.built.setdefault(self.key, value))

    def _ended(self, task: asyncio.Task[None]) -> None:
        if self.ready.done():
            if task.cancelling() and not self.keeper.closing:
                # Its loop ended with nothing closed. What it held is gone, and with it
                # whatever was built on that: the next loop builds again.
                self.keeper.built.clear()
                self.keeper.kept.clear()
            return
        del self.keeper.building[self.key]
        if not task.cancelled():
            self.ready.set_exception(typing.cast(BaseException, task.exception()))
        elif self.keeper.closing:
            self.ready.set_exception(self.keeper._refusal(self.key))
        else:  # its loop is ending, or its factory raised this
            self.ready.cancel()
            return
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

    async def close(self) -> None:
        if self.keeper.kept.get(self.key) is self:  # or it was let go, and made anew
            del self.keeper.kept[self.key]
            self.keeper.built.pop(self.key, None)
        self.stop.set()
        if not self.task.cancelled():  # it is when its loop ended before this
            await limited(self.task, name_of(self.key))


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


_LOOP = "{} needs the event loop to build: it can't be built before serving"


def _needs_the_loop(factory: Any) -> bool:
    """Whether ``factory`` is async, or is an async context manager class. What has to
    look up its settings first is too."""
    if isinstance(factory, One):
        return True
    if inspect.iscoroutinefunction(factory) or inspect.isasyncgenfunction(factory):
        return True
    return inspect.isclass(factory) and hasattr(factory, "__aenter__")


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
        self.stopping = False
        self.locks: dict[Any, threading.RLock] = {}  # build_now's, one for each key

    def register(self, key: Any, recipe: Recipe) -> None:
        """This container's own, before what any file registers. An error once ``key``
        is built (RULE-35)."""
        symbol = symbol_of(key)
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
        """``key`` resolves to ``value``, built by its caller and never torn down."""
        if (module := BRINGING.get()) is not None:
            self.meanings.bring(
                symbol_of(key), Recipe(_Giving(value, module), SINGLETON)
            )
            return
        symbol = self._replaceable(key)
        self.recipes.pop(symbol, None)
        self.values[symbol] = value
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
            wanted, optional = need_of(key)
            return self.lifetime_of(wanted) if optional else None
        if meaning.symbol in self.overrides:
            return None
        return meaning.recipe.lifetime if meaning.recipe else None

    def _missing(self, key: Any, asker: Any = None) -> Missing:
        bare = type_of(key)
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
            self.meanings.keys.check(key, asker)
        return await self.resolve(key, (), asker)

    def warn_of_the_file(self) -> None:
        """Says which names in the config file are no key, if it was read."""
        if (file := self.built.get(KeyFile)) is not None:
            self.meanings.keys.warn(file)

    def names(self, kind: Any) -> list[str]:
        """The labels that there are of ``kind``. Loads and reads nothing, so those that
        an ``@each`` lists aren't among them: ``all_names`` has those too."""
        return self.meanings.labels(kind)

    async def all_names(self, kind: Any) -> list[str]:
        """The labels that there are of ``kind``, with those of every ``@each``, whose
        settings are read for it. None of what they are for is built."""
        if kind is Client:
            return await self.meanings.clients.names(self)
        return await all_names(self, kind)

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
            return await self._build(meaning, path, self.stack)
        if call.ended:
            raise Miswired(
                f"{name_of(key)} is for one call, and the one that this task was "
                "started in has ended. Give the task one of its own: async with "
                "container.in_call()"
            )
        if key not in call.built:  # one call resolves its parameters one at a time
            call.built[key] = await self._build(meaning, path, call.stack)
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
            if keeper.closing:
                raise keeper._refusal(key)
            stack = keeper.stack
            kwargs = await self._needs(meaning, path)
            if key not in keeper.built and key not in keeper.building:
                if keeper.closing or keeper.stack is not stack:  # kwargs has closed too
                    raise keeper._refusal(key)
                _Kept(keeper, meaning, kwargs)
        if key in keeper.built:
            return keeper.built[key]
        kept = keeper.building[key]
        if not self.meanings.goes_on(kept.meaning, meaning):
            raise being_built(key)
        return await kept.result(path)

    async def _session(self, meaning: Meaning, path: tuple[Any, ...]) -> Any:
        key, recipe = meaning.symbol, meaning.recipe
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
        if self.closing:
            raise self._refusal(key)
        session = self.sessions.setdefault(slot, _Session(self.meanings))
        session.used, session.ttl = now, min(session.ttl, recipe.ttl)
        call = _CALL.get()
        if call is not None and call.container is self:
            session.used_in(call)
        return await self._once(session, meaning, path)

    async def _build(self, meaning: Meaning, path, stack: AsyncExitStack) -> Any:
        """A transient, in its caller's task and context."""
        if self.closing:
            raise self._refusal(meaning.symbol)
        kwargs = await self._needs(meaning, path)
        built = await _made(meaning.recipe.factory, kwargs)
        if not isinstance(built, AbstractAsyncContextManager):
            return built
        if stack is not self.stack:
            return await stack.enter_async_context(built)
        value = await built.__aenter__()  # kept until the container closes

        async def leave(*error: Any) -> Any:
            return await limited(built.__aexit__(*error), name_of(meaning.symbol))

        stack.push_async_exit(leave)
        return value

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
        """An error when what fills an interface has nothing to give, as what makes a
        server has when there is nothing to serve."""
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
                if type_of(wanted) is Property:
                    self.meanings.keys.check(parameter.annotation, factory)
                yield parameter.name, need
            elif parameter.default is parameter.empty:
                if optional:
                    yield parameter.name, None
                elif not takes_the_rest(parameter):
                    raise Miswired(
                        f"{name_of(factory)} needs {parameter.name!r}, "
                        "which has no registered type and no default"
                        + self._why_not(wanted, factory)
                    )

    def build_now(self, factory: Any, path: tuple[Any, ...] = ()) -> Any:
        """``factory`` called with its registered-type parameters, with no event loop.

        For code that is not async, such as adding a module. What a parameter needs
        must be a value, an override, a singleton already built, or a sync factory
        whose result needs no entering; anything else is a ``LookupError`` that says so,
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
            raise Missing(f"{name_of(key)} is being built: it can't be built twice")
        if self.closing:
            raise self._refusal(key)
        if _needs_the_loop(recipe.factory):
            raise Missing(_LOOP.format(name_of(key)))
        kwargs = self._arguments_now(recipe.factory, (*path, key), meaning)
        if recipe.lifetime != SINGLETON:
            return self._made_now(key, make(recipe.factory, kwargs))
        # Its needs are there by now, so two threads never wait for each other's.
        with self.locks.setdefault(key, threading.RLock()):
            if key in self.built:
                return self.built[key]
            # A context of its own, as a task of its own has (RULE-38).
            try:
                made = Context().run(lambda: make(recipe.factory, kwargs))
            except Exception as error:
                _mark(error, name_of(key), shared=True)
                raise
            built = self.built.setdefault(key, self._made_now(key, made))
            self.stack.callback(self.built.pop, key, None)
            return built

    def _made_now(self, key: Any, made: Any) -> Any:
        """``made``, refused when it has to be awaited or entered."""
        if inspect.iscoroutine(made):
            made.close()  # never awaited: say so by closing it, not by a warning
        if inspect.isawaitable(made) or isinstance(made, AbstractAsyncContextManager):
            raise Missing(_LOOP.format(name_of(key)))
        return made

    async def resolve_outside_call(self, key: Any) -> Any:
        """``key`` for code outside any call: only what lives until shutdown."""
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
                f"{name_of(wanted)} is a {SESSION}: it resolves only inside a call"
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
        self.hooks.add(Hook(moment, function, when=when), BRINGING.get())

    async def tell(self, moment: Any) -> None:
        """Calls every hook of ``moment``'s type, one after another, each with its needs
        filled and ``moment`` among them.

        First come this container's own, then the modules' and then the app's, and the
        other way round for a moment whose class says ``last_first`` (RULE-41). A method
        is called on what is built: whatever is kept here, and the transients of the
        call that tells (RULE-42). All are called, and then the errors come as one
        ``ExceptionGroup``, for whoever tells to decide what they mean (RULE-40).
        """
        errors: list[BaseException] = []
        called: dict[tuple[int, str], Found] = {}
        while found := self.hooks.next(moment, self._there(), called):
            called[found.key] = found
            task = asyncio.current_task()
            cancels = task.cancelling() if task else 0
            try:
                telling = self._tell_one(found.function, moment)
                await limited(telling, place_of(found.function))
            except asyncio.CancelledError as error:
                if task is None or task.cancelling() > cancels:
                    raise  # whoever tells is cancelled, and not something in the hook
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
                f"{name_of(wanted)}, a {lifetime}: a longer lifetime never "
                "depends on a shorter one"
            )

    async def end_session(self, value: Any) -> None:
        await self._end([slot for slot in self.sessions if slot[1] == value])

    async def _end(self, slots: Iterable[Any]) -> None:
        """The last created first, going on when one fails (RULE-45)."""
        ending = AsyncExitStack()
        for slot in slots:
            ending.push_async_callback(self.sessions.pop(slot)._close)
        await ending.aclose()

    async def aclose(self) -> None:
        """Tells ``Stopping`` (RULE-44), and then closes every open session and every
        singleton, each in reverse creation order.

        Whatever is asked for while it closes and isn't built is refused. The next use
        after it builds again.
        """
        if self.stopping:  # whoever began it closes everything
            return
        self.stopping = True
        try:
            await self.tell(Stopping())
        finally:
            await self._close_all()

    async def let_go(self, thing: Any) -> bool:
        """Closes ``thing`` now, when it was made here, and says whether it was. Who
        asks for it next has a new one."""
        symbols = [symbol for symbol, each in self.built.items() if each is thing]
        for symbol in reversed(symbols):
            if (kept := self.kept.get(symbol)) is not None:
                await kept.close()
            self.built.pop(symbol, None)
        return bool(symbols)

    async def _close_all(self) -> None:
        self.closing = True
        try:
            await self._end(list(self.sessions))
        finally:
            try:
                await self._close()
            finally:
                self.built.clear()
                self.kept.clear()
                self.meanings.built.clear()
                self.stack = AsyncExitStack()
                self.closing = self.stopping = False
