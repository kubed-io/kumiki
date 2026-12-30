"""The container: recipes keyed by type, built on first use, kept for their lifetime.

A recipe is a factory and a lifetime. A factory's parameters annotated with a
registered type are built first and passed in; any other parameter must have a
default. A factory may be sync or async, and when what it returns is an async context
manager, the container enters it and exits it at teardown. Three lifetimes, longest
first:

- **singleton:** once per container, kept until the container is closed;
- **session:** once per value of its ``by`` key, kept until the value goes unused
  for ``ttl`` seconds or is ended;
- **transient:** once per call, kept until the call ends.

A longer lifetime never depends on a shorter one, so a singleton that asks for a
session or a transient is refused when it is built.

What is kept for more than one asker, a singleton or a session, is built, held and
closed in a task of its own (RULE-38).
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import math
import sys
import threading
import typing
from collections.abc import Iterable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

SINGLETON, SESSION, TRANSIENT = "singleton", "session", "transient"
_RANK = {TRANSIENT: 0, SESSION: 1, SINGLETON: 2}


@dataclass(frozen=True)
class Recipe:
    factory: Any
    lifetime: str
    by: Any = None
    ttl: float = math.inf


class _Keeper:
    """What is kept together and closed together: a container's singletons, or the
    sessions of one value."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.built: dict[Any, Any] = {}
        self.building: dict[Any, _Kept] = {}
        self.stack = AsyncExitStack()  # closes in reverse, and goes on when one fails
        self.closing = False

    def _refusal(self, key: Any) -> RuntimeError:
        return RuntimeError(
            f"{name_of(key)} can't be built: the {self.name} is closing"
        )

    async def _close(self) -> None:
        """Ends the builds under way, then closes what was built, the last built first
        (RULE-45)."""
        self.closing = True
        try:
            if self.building:
                for kept in self.building.values():
                    kept.task.cancel()
                await asyncio.wait([kept.ready for kept in self.building.values()])
        finally:
            await self.stack.aclose()


class _Session(_Keeper):
    """Every session built for one value of one ``by`` key, ended together."""

    def __init__(self) -> None:
        super().__init__("session")
        self.ttl = math.inf
        self.used = monotonic()


class _Kept:
    """One thing that is kept, and the task that builds, holds and closes it (RULE-38).

    The task is asyncio's own, as nothing runs a container on trio. Its context has
    ``_BUILD`` and none of the asker's variables, so a loop that is started in it
    doesn't go on as that asker.
    """

    def __init__(
        self, keeper: _Keeper, key: Any, factory: Any, kwargs: dict[str, Any]
    ) -> None:
        self.keeper = keeper
        self.key = key
        self.ready: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self.stop = asyncio.Event()
        # What its factory waits for by itself, and the path it asked by.
        self.waits: tuple[_Kept, tuple[Any, ...]] | None = None
        keeper.building[key] = self
        context = Context()
        context.run(_BUILD.set, self)
        self.task = asyncio.create_task(self._run(factory, kwargs), context=context)
        self.task.add_done_callback(self._ended)

    async def _run(self, factory: Any, kwargs: dict[str, Any]) -> None:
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
        # A thread in build_now may have been first: everyone gets that one (RULE-5).
        self.ready.set_result(self.keeper.built.setdefault(self.key, value))

    def _ended(self, task: asyncio.Task[None]) -> None:
        if self.ready.done():
            if task.cancelling() and not self.keeper.closing:
                # Its loop ended with nothing closed. What it held is gone, and with it
                # whatever was built on that: the next loop builds again.
                self.keeper.built.clear()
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
        self.keeper.built.pop(self.key, None)
        self.stop.set()
        if not self.task.cancelled():  # it is when its loop ended before this
            await self.task


@dataclass
class _Call:
    """One call's transients, and the stack their context managers exit on."""

    container: Container
    built: dict[Any, Any] = field(default_factory=dict)
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)


_CALL: ContextVar[_Call | None] = ContextVar("kubed_core_call", default=None)

# The build that a task of the container's runs. It tells a factory that asks for
# something by itself that this one waits for it, where both would wait forever.
_BUILD: ContextVar[_Kept | None] = ContextVar("kubed_core_build", default=None)


def name_of(key: Any) -> str:
    if typing.get_origin(key) is not None:  # a subscripted key names its argument too
        return repr(key)
    return getattr(key, "__qualname__", None) or repr(key)


def _cycle(steps: Iterable[Any]) -> TypeError:
    return TypeError(" -> ".join(name_of(k) for k in steps) + " is a cycle")


def _key_of(annotation: Any) -> Any:
    """The key a parameter asks for: its type, or the type inside ``Annotated``."""
    if typing.get_origin(annotation) is typing.Annotated:
        return typing.get_args(annotation)[0]
    return annotation


def _globals_of(factory: Any) -> dict[str, Any]:
    """The globals of the function the signature is read from.

    A class reads, as ``inspect.signature`` does, the first of ``__new__`` and
    ``__init__`` its MRO defines in Python; any other callable that is not a function
    reads its class's ``__call__``.
    """
    seen = set()
    while id(factory) not in seen:
        seen.add(id(factory))
        if isinstance(factory, functools.partial):
            factory = factory.func
        elif hasattr(factory, "__wrapped__"):
            factory = factory.__wrapped__
        else:
            break
    else:
        raise ValueError(f"wrapper loop when unwrapping {name_of(factory)}")
    if inspect.isclass(factory):
        for base in factory.__mro__:
            for method in ("__new__", "__init__"):
                found = base.__dict__.get(method)
                found = inspect.unwrap(getattr(found, "__func__", found))
                if hasattr(found, "__globals__"):
                    return found.__globals__
        return {}
    if not (inspect.isroutine(factory) or hasattr(factory, "__globals__")):
        factory = type(factory).__call__
    return getattr(factory, "__globals__", {})


def _parameters(factory: Any) -> list[inspect.Parameter]:
    """A factory's parameters, string annotations evaluated; never its return."""
    options: dict[str, Any] = {}
    if sys.version_info >= (3, 14):
        # PEP 649 defers annotations; evaluating them whole would read the return,
        # which may name a type that is gone. FORWARDREF leaves an unresolved name as
        # a ForwardRef.
        import annotationlib

        options["annotation_format"] = annotationlib.Format.FORWARDREF
    try:
        parameters = list(inspect.signature(factory, **options).parameters.values())
    except ValueError:  # a builtin with no signature takes nothing from us
        return []
    namespace = _globals_of(factory)
    return [
        p.replace(annotation=_evaluated(p.annotation, namespace)) for p in parameters
    ]


def _evaluated(annotation: Any, namespace: dict[str, Any]) -> Any:
    """``annotation`` with a string, or a 3.14 ``ForwardRef``, evaluated in
    ``namespace``; an unknown name is a ``NameError``."""
    if isinstance(annotation, typing.ForwardRef):
        annotation = annotation.__forward_arg__
    return eval(annotation, namespace) if isinstance(annotation, str) else annotation


_LOOP = "{} needs the event loop to build: it can't be built before serving"


def _needs_the_loop(factory: Any) -> bool:
    """Whether ``factory`` is async, or is an async context manager class."""
    if inspect.iscoroutinefunction(factory) or inspect.isasyncgenfunction(factory):
        return True
    return inspect.isclass(factory) and hasattr(factory, "__aenter__")


async def _made(factory: Any, kwargs: dict[str, Any]) -> Any:
    made = factory(**kwargs)
    return await made if inspect.isawaitable(made) else made


class Container(_Keeper):
    def __init__(
        self,
        *,
        name: str = "container",
        hints: Mapping[str, str] | None = None,
        resolver: str = "resolve()",
    ) -> None:
        """``name`` and ``resolver`` are what messages call this container and its
        owner's way in from outside a call. ``hints`` is what an unregistered key's
        ``LookupError`` adds, keyed by "module.qualname", so that nothing is imported
        for the types it names."""
        super().__init__(name)
        self.hints = dict(hints or {})
        self.resolver = resolver
        self.recipes: dict[Any, Recipe] = {}
        self.values: dict[Any, Any] = {}
        self.overrides: dict[Any, Any] = {}
        self.sessions: dict[tuple[Any, Any], _Session] = {}
        self.locks: dict[Any, threading.RLock] = {}  # build_now's, one for each key

    def register(self, key: Any, recipe: Recipe) -> None:
        self.values.pop(key, None)
        self.recipes[key] = recipe

    def provide(self, key: Any, value: Any) -> None:
        """``key`` resolves to ``value``, built by its caller and never torn down."""
        self.recipes.pop(key, None)
        self.values[key] = value

    def knows(self, key: Any) -> bool:
        try:
            return key in self.overrides or key in self.values or key in self.recipes
        except TypeError:  # an unhashable annotation is never a key
            return False

    def lifetime_of(self, key: Any) -> str | None:
        """The lifetime ``key`` is built with, or None for a value or an override."""
        if key in self.overrides or key in self.values:
            return None
        recipe = self.recipes.get(key)
        return recipe.lifetime if recipe else None

    async def resolve(self, key: Any, path: tuple[Any, ...] = ()) -> Any:
        if key in self.overrides:
            return self.overrides[key]
        if key in self.values:
            return self.values[key]
        if key not in self.recipes:
            hint = self.hints.get(f"{getattr(key, '__module__', '')}.{name_of(key)}")
            raise LookupError(
                f"{name_of(key)} is not registered with this {self.name}"
                + (f": {hint}" if hint else "")
            )
        if key in path:
            raise _cycle((*path, key))
        recipe, path = self.recipes[key], (*path, key)
        if recipe.lifetime == SINGLETON:
            return await self._once(self, key, recipe, path)
        if recipe.lifetime == SESSION:
            return await self._session(key, recipe, path)
        call = _CALL.get()
        if call is None or call.container is not self:  # no call: nothing to share
            return await self._build(key, recipe, path, self.stack)
        if key not in call.built:  # one call resolves its parameters one at a time
            call.built[key] = await self._build(key, recipe, path, call.stack)
        return call.built[key]

    async def _once(self, keeper: _Keeper, key, recipe: Recipe, path) -> Any:
        """Built once into ``keeper``, however many ask for it at once (RULE-39).

        Each asker resolves what it needs, and the build starts when that is there. So
        no build waits for one that its factory's signature names, and whoever asks for
        a loop finds it in their own path (RULE-3).
        """
        if key in keeper.built:
            return keeper.built[key]
        if key not in keeper.building:
            if keeper.closing:
                raise keeper._refusal(key)
            stack = keeper.stack
            kwargs = await self._needs(key, recipe, path)
            if key not in keeper.built and key not in keeper.building:
                if keeper.closing or keeper.stack is not stack:  # kwargs has closed too
                    raise keeper._refusal(key)
                _Kept(keeper, key, recipe.factory, kwargs)
        if key in keeper.built:
            return keeper.built[key]
        return await keeper.building[key].result(path)

    async def _session(self, key: Any, recipe: Recipe, path: tuple[Any, ...]) -> Any:
        slot = (recipe.by, await self.resolve(recipe.by, path))
        now = monotonic()
        stale = [
            s
            for s, open_ in self.sessions.items()
            if now - open_.used > open_.ttl and not open_.building
        ]
        if stale:
            await self._end(stale)
        if self.closing:
            raise self._refusal(key)
        session = self.sessions.setdefault(slot, _Session())
        session.used, session.ttl = now, min(session.ttl, recipe.ttl)
        return await self._once(session, key, recipe, path)

    async def _build(self, key, recipe: Recipe, path, stack: AsyncExitStack) -> Any:
        """A transient, in its caller's task and context."""
        if self.closing:
            raise self._refusal(key)
        built = await _made(recipe.factory, await self._needs(key, recipe, path))
        if isinstance(built, AbstractAsyncContextManager):
            built = await stack.enter_async_context(built)
        return built

    async def _needs(self, key: Any, recipe: Recipe, path) -> dict[str, Any]:
        return await self._arguments(
            recipe.factory,
            path,
            lambda wanted: self._check_order(key, recipe, wanted),
        )

    async def _arguments(self, factory: Any, path, check=None) -> dict[str, Any]:
        """``factory``'s parameters of a registered type, resolved; any other
        parameter must have a default."""
        kwargs = {}
        for parameter in _parameters(factory):
            wanted = _key_of(parameter.annotation)
            if self.knows(wanted):
                if check is not None:
                    check(wanted)
                kwargs[parameter.name] = await self.resolve(wanted, path)
            elif parameter.default is parameter.empty and parameter.kind not in (
                parameter.VAR_POSITIONAL,
                parameter.VAR_KEYWORD,
            ):
                raise TypeError(
                    f"{name_of(factory)} needs {parameter.name!r}, "
                    "which has no registered type and no default"
                )
        return kwargs

    def build_now(self, factory: Any, path: tuple[Any, ...] = ()) -> Any:
        """``factory`` called with its registered-type parameters, with no event loop.

        For code that is not async, such as adding a plugin. What a parameter needs
        must be a value, an override, a singleton already built, or a sync factory
        whose result needs no entering; anything else is a ``LookupError`` that says so,
        and an async factory is refused without being called. A singleton that a
        ``resolve`` is building is refused too, so it is never built twice.
        """
        return factory(**self._arguments_now(factory, path))

    def _arguments_now(self, factory: Any, path: tuple[Any, ...]) -> dict[str, Any]:
        kwargs = {}
        for parameter in _parameters(factory):
            wanted = _key_of(parameter.annotation)
            if self.knows(wanted):
                kwargs[parameter.name] = self._now(wanted, path)
            elif parameter.default is parameter.empty and parameter.kind not in (
                parameter.VAR_POSITIONAL,
                parameter.VAR_KEYWORD,
            ):
                raise TypeError(
                    f"{name_of(factory)} needs {parameter.name!r}, "
                    "which has no registered type and no default"
                )
        return kwargs

    def _now(self, key: Any, path: tuple[Any, ...]) -> Any:
        if key in self.overrides:
            return self.overrides[key]
        if key in self.values:
            return self.values[key]
        if key in self.built:
            return self.built[key]
        if key in path:
            raise _cycle((*path, key))
        recipe = self.recipes[key]
        if recipe.lifetime == SESSION:
            raise LookupError(
                f"{name_of(key)} is a {SESSION}: it resolves only in a call"
            )
        if key in self.building:
            raise LookupError(f"{name_of(key)} is being built: it can't be built twice")
        if self.closing:
            raise self._refusal(key)
        if _needs_the_loop(recipe.factory):
            raise LookupError(_LOOP.format(name_of(key)))
        kwargs = self._arguments_now(recipe.factory, (*path, key))
        if recipe.lifetime != SINGLETON:
            return self._made_now(key, recipe.factory(**kwargs))
        # Its needs are there by now, so two threads never wait for each other's.
        with self.locks.setdefault(key, threading.RLock()):
            if key in self.built:
                return self.built[key]
            # A context of its own, as a task of its own has (RULE-38).
            made = Context().run(lambda: recipe.factory(**kwargs))
            built = self.built.setdefault(key, self._made_now(key, made))
            self.stack.callback(self.built.pop, key, None)
            return built

    def _made_now(self, key: Any, made: Any) -> Any:
        """``made``, refused when it has to be awaited or entered."""
        if inspect.iscoroutine(made):
            made.close()  # never awaited: say so by closing it, not by a warning
        if inspect.isawaitable(made) or isinstance(made, AbstractAsyncContextManager):
            raise LookupError(_LOOP.format(name_of(key)))
        return made

    async def resolve_outside_call(self, key: Any) -> Any:
        """``key`` for code outside any call: only what lives until shutdown."""
        lifetime = self.lifetime_of(key)
        if lifetime in (TRANSIENT, SESSION):
            raise LookupError(
                f"{name_of(key)} is a {lifetime}: {self.resolver} outside a call "
                "resolves only what lives until shutdown"
            )
        return await self.resolve(key)

    async def call(self, fn: Any) -> Any:
        """``fn`` called as a factory is: its registered-type parameters resolved."""

        def refuse_session(wanted: Any) -> None:
            if self.lifetime_of(wanted) == SESSION:  # no request, so no session value
                raise LookupError(
                    f"{name_of(wanted)} is a {SESSION}: it resolves only inside a call"
                )

        built = fn(**await self._arguments(fn, (), refuse_session))
        if inspect.isawaitable(built):
            built = await built
        return built

    def _check_order(self, key: Any, recipe: Recipe, wanted: Any) -> None:
        other = self.recipes.get(wanted)
        if other is None or wanted in self.overrides or wanted == recipe.by:
            return  # a value, an override or the session's own key: none expire
        if _RANK[other.lifetime] < _RANK[recipe.lifetime]:
            raise TypeError(
                f"{name_of(key)} is a {recipe.lifetime} and cannot depend on "
                f"{name_of(wanted)}, a {other.lifetime}: a longer lifetime never "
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
        """Every open session, then every singleton, each in reverse creation order.

        Whatever is asked for meanwhile and isn't built is refused. The next use after
        it builds again.
        """
        if self.closing:  # whoever began it closes everything
            return
        self.closing = True
        try:
            await self._end(list(self.sessions))
        finally:
            try:
                await self._close()
            finally:
                self.built.clear()
                self.stack = AsyncExitStack()
                self.closing = False
