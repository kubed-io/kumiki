"""A container that closes what it made, as ``QuickMCP`` has always had: when its
lifespan ends, when a session does, and in the reverse order of building.

An app on ``kubed.core`` has none of it. There the app's own code ends what it uses.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from typing import Any

from kubed.core import Container as Core
from kubed.core import Recipe, name_of
from kubed.core.container.container import _LOOP, _Keeper, _Kept, _made, _Session
from kubed.core.errors import Missing


class _Closes(_Keeper):
    def __init__(self, *given: Any, **how: Any) -> None:
        super().__init__(*given, **how)
        self.stack = AsyncExitStack()  # closes in reverse, and goes on when one fails
        self.closing = False

    def _refusal(self, key: Any) -> RuntimeError:
        return RuntimeError(
            f"{name_of(key)} can't be built: the {self.kind} is closing"
        )

    async def _close(self) -> None:
        """Ends the builds under way, then closes what was built, the last built
        first."""
        self.closing = True
        try:
            if self.building:
                for kept in self.building.values():
                    kept.task.cancel()
                await asyncio.wait([kept.ready for kept in self.building.values()])
        finally:
            await self.stack.aclose()


class _ClosingSession(_Closes, _Session):
    """Every session built for one value of one ``by`` key, closed together."""


class _Held(_Kept):
    """One thing that is kept, and the task that builds, holds and closes it."""

    keeper: Any

    def __init__(self, *given: Any) -> None:
        self.stop = asyncio.Event()
        super().__init__(*given)

    async def _lives(self, factory: Any, kwargs: dict[str, Any]) -> None:
        made = await _made(factory, kwargs)
        if not isinstance(made, AbstractAsyncContextManager):
            self._keep(made)
            return
        async with made as value:
            self._keep(value)
            try:
                await self.stop.wait()
            except asyncio.CancelledError as cancelled:
                if not self.stop.is_set():
                    raise
                # Whoever closes was cancelled before this went on. That is for the
                # closing to meet, and not a reason to skip it. Its text is how a cancel
                # scope of anyio's knows its own.
                self.task.cancel(*cancelled.args)

    def _keep(self, value: Any) -> None:
        if self.keeper.closing:  # it was told to end, and was built all the same
            raise self.keeper._refusal(self.key)
        super()._keep(value)
        self.keeper.stack.push_async_callback(self.close)

    def _ended(self, task: asyncio.Task[None]) -> None:
        if self.ready.done():
            if task.cancelling() and not self.keeper.closing:
                # Its loop ended with nothing closed. What it held is gone, and with it
                # whatever was built on that: the next loop builds again.
                self.keeper.built.clear()
        elif task.cancelled() and self.keeper.closing:
            del self.keeper.building[self.key]
            self.ready.set_exception(self.keeper._refusal(self.key))
            self.ready.exception()  # asyncio logs one that nobody reads
        else:
            super()._ended(task)

    async def close(self) -> None:
        self.keeper.built.pop(self.key, None)
        self.stop.set()
        if not self.task.cancelled():  # it is when its loop ended before this
            await self.task


class Container(_Closes, Core):
    """A singleton and a session can be async context managers here. They are entered
    when they are built, and left when this closes or the session ends."""

    def _check_kept(self, recipe: Recipe) -> None:
        """All of them can be closed here."""

    def _new_session(self) -> _Session:
        return _ClosingSession(self.meanings)

    async def _once(self, keeper: Any, meaning: Any, path: tuple[Any, ...]) -> Any:
        key = meaning.symbol
        if key not in keeper.built and key not in keeper.building:
            if keeper.closing:
                raise keeper._refusal(key)
            stack = keeper.stack
            kwargs = await self._needs(meaning, path)
            if key not in keeper.built and key not in keeper.building:
                if keeper.closing or keeper.stack is not stack:  # kwargs has closed too
                    raise keeper._refusal(key)
                _Held(keeper, meaning, kwargs)
        return await super()._once(keeper, meaning, path)

    async def _session(self, meaning: Any, path: tuple[Any, ...]) -> Any:
        if self.closing:
            raise self._refusal(meaning.symbol)
        return await super()._session(meaning, path)

    async def _build(self, meaning: Any, path: tuple[Any, ...], call: Any) -> Any:
        """A transient that is asked for outside of any call is kept until this
        closes."""
        if self.closing:
            raise self._refusal(meaning.symbol)
        if call is not None:
            return await super()._build(meaning, path, call)
        kwargs = await self._needs(meaning, path)
        built = await _made(meaning.recipe.factory, kwargs)
        if not isinstance(built, AbstractAsyncContextManager):
            return built
        return await self.stack.enter_async_context(built)

    def _made_now(self, key: Any, made: Any) -> Any:
        if isinstance(made, AbstractAsyncContextManager):
            raise Missing(_LOOP.format(name_of(key)))
        return super()._made_now(key, made)

    async def _end(self, slots: Iterable[Any]) -> None:
        """The last created first, going on when one fails."""
        ending = AsyncExitStack()
        for slot in slots:
            ending.push_async_callback(self.sessions.pop(slot)._close)  # type: ignore[attr-defined]
        await ending.aclose()

    async def aclose(self) -> None:
        """Closes every open session and every singleton, each in reverse creation
        order. Whatever is asked for while it closes and isn't built is refused. The
        next use after it builds again."""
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
                self.meanings.built.clear()
                self.stack = AsyncExitStack()
                self.closing = False
