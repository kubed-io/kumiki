"""``Principal``: who asks.

Whoever needs one gets that of the request which is being answered. An edge that checks
who asks says it with ``acting_as``. Where nobody is checked, as in a command, a worker
or an app with no sign-in, it is the anonymous admin: the app itself is at work.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .container.container import _CALL, _Call
from .registry.registry import provide
from .registry.symbols import TRANSIENT

__all__ = ["ANONYMOUS", "NOBODY", "Principal", "acting_as"]


@dataclass(frozen=True)
class Principal:
    """What an app knows of whoever asks. It never has the token that was sent.

    ``kind`` is how they signed in: ``token``, ``oidc`` or a word of the app's own. It
    is ``anonymous`` where nobody is checked, and ``nobody`` for somebody who is, and
    has not signed in. ``subject`` is always the same for one person, and ``name`` and
    ``email`` are for people to read. What an admin may do, and everybody else, is for
    the app to say.
    """

    kind: str
    subject: str
    name: str | None = None
    email: str | None = field(default=None, repr=False)
    roles: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    scopes: frozenset[str] = frozenset()
    admin: bool = False
    claims: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("roles", "groups", "scopes"):
            given = getattr(self, name)
            if isinstance(given, str):  # which would be a set of letters
                raise TypeError(f"{name} are several: {{{given!r}}}, and not {given!r}")
            object.__setattr__(self, name, frozenset(given))
        object.__setattr__(self, "claims", MappingProxyType(dict(self.claims)))


ANONYMOUS = Principal("anonymous", "anonymous", admin=True)
NOBODY = Principal("nobody", "nobody")

# Where an edge leaves it in the scope of an HTTP request, for another one inside.
WHO = "kubed.principal"

_CURRENT: ContextVar[Principal | None] = ContextVar("kubed_principal", default=None)


def current() -> Principal:
    return _CURRENT.get() or ANONYMOUS


def is_known() -> bool:
    """Whether somebody has said who asks. An edge that always does can tell by it that
    it was lost on the way, as in a task, and then it isn't the anonymous admin."""
    return _CURRENT.get() is not None


@contextmanager
def acting_as(principal: Principal) -> Iterator[Principal]:
    """What is asked for inside is asked by ``principal``. It is for what finds out who
    asks, and for a test:

        with acting_as(Principal("oidc", "ann", roles={"editor"})):
            await app.container.call(forget, region="north")
    """
    if not isinstance(principal, Principal):
        raise TypeError(f"{principal!r} is no Principal")
    if principal is _CURRENT.get():
        yield principal
        return
    call = _CALL.get()
    # What the open call has built already can be another one's. It closes the new ones.
    fresh = _Call(call.container, stack=call.stack) if call else None
    if call and fresh:
        fresh.ended = call.ended
    who, within = _CURRENT.set(principal), _CALL.set(fresh)
    try:
        yield principal
    finally:
        _CALL.reset(within)
        _CURRENT.reset(who)


@provide(lifetime=TRANSIENT)
def principal() -> Principal:
    return current()
