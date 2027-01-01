"""``@public`` and ``@requires``: who may ask for what a function answers.

They leave a mark and change nothing else, so a function that code calls is only a
function. Whoever serves it reads the mark: ``kubed.http`` before a route, and
``kubed.mcp`` before a tool, a resource or a prompt.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from ..errors import Denied
from .annotations import TRAITS
from .symbols import name_of

if TYPE_CHECKING:
    from ..principal import Principal

T = TypeVar("T")

_ACCESS = "__kubed_access__"


@dataclass(frozen=True)
class Access:
    """Who may. As it is, whoever has signed in."""

    public: bool = False
    roles: frozenset[str] = frozenset()
    admin: bool = False

    def check(self, who: Principal) -> None:
        """Raises ``Denied`` when ``who`` lacks what this asks for."""
        if who.admin or not (self.admin or self.roles):
            return
        if self.admin:
            raise Denied("this is for an admin alone")
        if not self.roles & who.roles:
            roles = ", ".join(sorted(self.roles))
            raise Denied(f"this needs one of the roles {roles}")


SIGNED_IN = Access()


def public(what: T) -> T:
    """Has ``what`` answer whoever asks, when everything else asks who it is.

        @api.get("/hello")
        @public
        async def hello(who: Principal) -> str: ...

    It goes on an endpoint, and on what a hook puts in: a function, a class, a folder as
    in ``public(StaticFiles(...))``, or an app. On a class it is for each of its methods
    that has no mark of its own. Nothing is asked of somebody who sent a wrong token
    either: that is ``nobody``, as without one.
    """
    _leave(what, Access(public=True))
    return what


def requires(*roles: str, admin: bool = False) -> Callable[[T], T]:
    """Has ``what`` answer only somebody with one of ``roles``, or an admin, who always
    may. With ``admin=True`` it is an admin alone.

        @api.delete("/forecasts/{region}")
        @mcp.tool
        @requires("editor")
        async def forget(region: str) -> str: ...

    It may stand before or after the others, and goes wherever ``public`` does.
    """
    texts = all(isinstance(each, str) and each.strip() for each in roles)
    if not texts or bool(roles) == admin:
        raise TypeError('say who may: @requires("editor"), or @requires(admin=True)')

    def made(what: T) -> T:
        access = Access(roles=frozenset(roles), admin=admin)
        _leave(what, access)
        # Something in between may have been registered, without what is around it.
        inner: Any = _function_of(what)
        while (inner := getattr(inner, "__wrapped__", None)) is not None:
            with suppress(AttributeError):  # a builtin has no room for it
                _leave(inner, access)
        return what

    return made


def _function_of(what: Any) -> Any:
    return what.__func__ if isinstance(what, (classmethod, staticmethod)) else what


def _leave(what: Any, access: Access) -> None:
    if inspect.ismethod(what):
        raise TypeError(
            f"{name_of(what)} is a method of something that is made: write the mark "
            "where the method is defined"
        )
    what = _function_of(what)
    # Of its own: a class may say something else than its base does.
    had = getattr(what, "__dict__", {}).get(_ACCESS)
    if had not in (None, access):
        raise TypeError(
            f"{name_of(what)} says twice who may ask for it: one @public, or one "
            "@requires with all the roles"
        )
    setattr(what, _ACCESS, access)


def _mark_on(thing: Any) -> Access | None:
    found = getattr(thing, _ACCESS, None)
    return found if isinstance(found, Access) else None  # some answer for any name


def access_of(thing: Any) -> Access | None:
    """The mark that is nearest to ``thing``: its own, or that of what it is around."""
    while isinstance(thing, functools.partial):
        if (found := _mark_on(thing)) is not None:
            return found
        thing = thing.func
    return _mark_on(inspect.unwrap(thing, stop=lambda each: _mark_on(each) is not None))


def access_in(cls: type, attribute: str) -> Access | None:
    """The mark of a method, by the nearest class that says something of it or of all
    its methods. One that overrides another is what that was, as with ``@api.get``, and
    so it is as closed."""
    for base in cls.__mro__:
        member = _function_of(vars(base).get(attribute))
        found = access_of(member) if member is not None else None
        if found := found or vars(base).get(_ACCESS):
            return found
    for trait in getattr(cls, TRAITS, ()):  # what is written over the trait's
        if found := access_in(trait, attribute):
            return found
    return None


def with_access(made: Any, access: Access) -> Any:
    """``made``, which nobody else has, with that mark."""
    setattr(made, _ACCESS, access)
    return made
