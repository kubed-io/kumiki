"""``References``: finds what any URI stands for, by whoever answers its scheme."""

from __future__ import annotations

import builtins
import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any

from ..container.container import _has_to_wait
from ..errors import Invalid, Missing, NotFound
from ..interfaces.reference import Reference
from ..logs.urls import _userinfo_masked
from ..registry.registry import provide
from ..registry.symbols import Label, label_of, place_of
from ..waiting import is_async

if TYPE_CHECKING:
    from ..container import Container as THE_CONTAINER
else:
    from ..registry.registry import THE_CONTAINER


class Unanswered(Missing):
    """Nobody answers the scheme of a URI. It says which there are, and not the rest of
    the URI, since that may be a password that happens to look like one."""


@provide
class References:
    """The schemes that are answered, each by a ``Reference``. Only one that is asked
    for is made.

        async def read(references: References, uri: str):
            return await references.get(uri)  # op://vault/item

    A URI that is in the config needs nothing of this: who asks for the setting has the
    value.
    """

    def __init__(self, container: THE_CONTAINER) -> None:
        self._container = container

    def list(self) -> builtins.list[str]:
        """Each scheme that is answered, such as ``op``. One that was moved is, by both
        names."""
        meanings = self._container.meanings
        moved = [each.change.old for each in meanings.changes.of(Reference)]
        old = [label_of(each) or "" for each in moved if meanings.has(each)]
        return sorted({*self._container.names(Reference), *old})

    async def get(self, uri: str) -> str:
        """The text at ``uri``, asked for anew each time. ``NotFound`` when there is
        none."""
        who = await self.who(uri)
        found = who(uri)
        return _text(who, await found if inspect.isawaitable(found) else found, uri)

    def get_now(self, uri: str) -> str:
        """The same for who can't wait. An error whose ``waits`` is true when somebody
        has to: who answers is async, or something that it needs is."""
        who = self.who_now(uri)
        found = who(uri)
        if inspect.isawaitable(found):
            if inspect.iscoroutine(found):
                found.close()
            raise _async(uri)
        return _text(who, found, uri)

    # -- for a config service alone ----------------------------------------------------

    async def who(self, uri: str) -> Any:
        """Who answers it, made by now. So what goes wrong with that isn't taken for a
        URI where nothing is."""
        return await self._container.resolve(self._symbol(uri), (), type(self))

    def who_now(self, uri: str) -> Any:
        """``who``, as ``get_now`` has it. Nobody is asked yet."""
        who = self._container._now(self._symbol(uri), (), type(self))
        if is_async(getattr(who, "function", who)):
            raise _async(uri)
        return who

    def now(self, uri: str) -> Callable[[], str] | None:
        """Gives the text anew whenever it is called, for one with ``each_time``. None
        for any other, which has to be waited for."""
        symbol = self._symbol(uri)
        meaning = self._container.meanings.of(symbol)
        made = meaning.steps[0] if meaning else None
        says = made.factory if made else self._container.values.get(symbol)
        if not getattr(says, "each_time", False):
            return None
        who = self._container._now(symbol, (), type(self))
        return lambda: _text(who, who(uri), uri)

    def _symbol(self, uri: str) -> Any:
        scheme, there_is_one, _ = uri.partition("://")
        if not there_is_one:
            raise Invalid("what was asked for is no URI: it has no scheme")
        symbol, meanings = Annotated[Reference, Label(scheme)], self._container.meanings
        if not meanings.has(symbol):
            there = ", ".join(f"{each}://" for each in self.list()) or "nothing"
            raise Unanswered(
                f"nothing answers {scheme}://{meanings.changes.why(symbol)}. There is "
                f"{there}{meanings.left_out(symbol)}"
            )
        return symbol


def _async(uri: str) -> Missing:
    return _has_to_wait(f"what answers {uri.partition('://')[0]}:// is async")


def _text(who: Any, found: Any, uri: str) -> str:
    if isinstance(found, bytes):
        try:
            found = found.decode()
        except UnicodeDecodeError:
            raise NotFound(f"no UTF-8 text at {_userinfo_masked(uri)}") from None
    if not isinstance(found, str):
        made, kind = getattr(who, "function", who), type(found).__name__
        raise TypeError(
            f"{place_of(made)} gave a {kind} for {_userinfo_masked(uri)}, and no text"
        )
    if not found.strip():  # as an env var that is blank
        raise NotFound(f"blank text at {_userinfo_masked(uri)}")
    return found
