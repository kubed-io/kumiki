"""``@reference``: who answers a scheme, such as ``op://``, and how a URI is asked for.

Who answers one is a thing in the container like any other. It is of the type
``Reference``, and the scheme is the label. So it is built when the first URI of it is
asked for, with the client that it needs, and an app replaces, removes and moves it as
it does anything else.

``env://`` and ``file://`` are the config's own, which reads them by itself.
"""

from __future__ import annotations

import copy
import inspect
import os
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, TypeVar, overload

from ..errors import Invalid, KubedError, Misconfigured, Missing, NotFound
from . import registry
from .annotations import signature_of
from .hooks import check_called_once
from .symbols import Label, place_of, symbol_of

if TYPE_CHECKING:
    from pydantic import SecretBytes, SecretStr

    # One value that was given as a URI. ``Reference`` here is who answers one.
    from kubed.config import Reference as GivenReference

    from ..container import Container as THE_CONTAINER
else:
    from .registry import THE_CONTAINER

F = TypeVar("F", bound=Callable[..., Any])

OWN = ("env", "file")  # the schemes that the config answers itself
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")


class Reference:
    """Answers one scheme: it is called with a URI, and gives the text that is there."""

    def __init__(self, function: Callable[..., Any], **needs: Any) -> None:
        self.function, self.needs = function, needs

    async def __call__(self, uri: str) -> str | bytes:
        found = self.function(uri, **self.needs)
        return await found if inspect.isawaitable(found) else found


def reference(scheme: str) -> Callable[[F], F]:
    """Has a function answer a scheme: with ``@reference("op")`` it is called with each
    ``op://...``, as its first parameter, and gives the text that is there, or its bytes
    in UTF-8. It can be async.

    Its other parameters are needs. They are built when the first such URI is asked for,
    and shared. It raises ``NotFound`` when nothing is there. Whatever it gives isn't
    kept for the next one who asks.
    """
    if not isinstance(scheme, str) or not _SCHEME.fullmatch(scheme):
        raise ValueError(f'@reference takes a scheme, as in "op", and not {scheme!r}')
    if scheme in OWN:
        raise ValueError(f"{scheme}:// is read by the config itself")

    def record(function: F) -> F:
        check_called_once(function, "@reference")
        if "." in getattr(function, "__qualname__", "."):
            raise TypeError(
                f"{place_of(function)} isn't a function of a module, and @reference is "
                "for one: what it works on is a parameter of it"
            )
        first = next(iter(signature_of(function).parameters.values()), None)
        if first is None or first.kind not in _POSITIONAL:
            raise TypeError(f"{place_of(function)} has no first parameter for the URI")
        registry.CLASSIFIERS.append(_Answers(function, scheme))
        return function

    return record


_POSITIONAL = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)


class _Answers(registry.Classifier):
    stands_for = False

    def __init__(self, function: Any, scheme: str) -> None:
        super().__init__(function, _symbol(scheme))

    def _read(self) -> tuple[Any, Any]:
        return symbol_of(self.given), _Making(self.made)


class _Making:
    """Makes the ``Reference`` of a function. It needs what that does, but for the URI,
    and is from where that is."""

    def __init__(self, function: Any) -> None:
        self.__wrapped__ = function
        self.__module__, self.__qualname__ = function.__module__, function.__qualname__

    @property
    def __signature__(self) -> inspect.Signature:
        # Not before it is needed: a name in it can be defined further down.
        whole = signature_of(self.__wrapped__)
        return whole.replace(parameters=list(whole.parameters.values())[1:])

    def __call__(self, **needs: Any) -> Reference:
        return Reference(self.__wrapped__, **needs)


@registry.provide
class References:
    """Reference: finds what a URI stands for, by whoever answers its scheme.

    Whatever wants the value at a URI that is known only then needs this. A URI that is
    in the config needs nothing: who asks for the key has the value.
    """

    def __init__(self, container: THE_CONTAINER) -> None:
        self._container = container
        # What was found last at each reference of the config, or why nothing was. The
        # secrets read it here, as they can't wait for anybody.
        self._last: dict[str, tuple[str, str]] = {}

    async def get(self, uri: str) -> str:
        """The text at ``uri``, asked for anew each time. ``NotFound`` when there is
        none."""
        scheme, there_is_one, _ = uri.partition("://")
        if not there_is_one:
            raise Invalid("what was asked for is no URI: it has no scheme")
        if scheme in OWN:
            return _read_here(uri)
        if not self._is_answered(scheme):
            raise Missing(self._unanswered(scheme))
        return await self._text(await self._who(scheme), uri)

    @overload
    async def again(self, secret: SecretStr) -> str: ...
    @overload
    async def again(self, secret: SecretBytes) -> bytes: ...
    async def again(self, secret: Any) -> Any:
        """The text of a secret of the config as it is now, for one that may have
        changed. What it was given as a reference to is asked again, and from then on
        ``get_secret_value()`` gives this one too. One that was given as it is has no
        other."""
        from kubed.config import ConfigError, reference_of

        given = reference_of(secret)
        if given is not None and given.scheme not in OWN:
            await self._ask(given)
        try:
            return secret.get_secret_value()
        except ConfigError as error:
            raise Misconfigured(str(error)) from None

    async def find(self, references: Iterable[GivenReference]) -> None:
        """Asks for each of these, so that ``last`` has it. Nobody is asked while one of
        them has a scheme that nobody answers.

        One after another, and in the task of whoever asks: that is how a loop is
        found (RULE-3).
        """
        each_once = {each.uri: each for each in references}.values()
        wrong = []
        for each in each_once:
            with _said_for(each):
                if not self._is_answered(each.scheme):
                    wrong.append(f"{each}: {self._unanswered(each.scheme)}")
        if wrong:
            hint = "a secret that is itself a URL needs references=False on its field"
            raise Misconfigured("; ".join(wrong), detail=hint)
        for each in each_once:
            await self._ask(each)

    def last(self, uri: str) -> str:
        """What was found at ``uri`` the last time, for the config to check."""
        from kubed.config.references.readers import _ReadFailed

        text, why = self._last[uri]
        if why:
            raise _ReadFailed(why)
        return text

    async def _ask(self, given: GivenReference) -> None:
        with _said_for(given):
            who = await self._who(given.scheme)
            try:
                self._last[given.uri] = await self._text(who, given.uri), ""
            except NotFound as error:  # which whoever reads it says
                why = "; ".join(filter(None, [str(error), error.detail]))
                if given.shown not in why:
                    why = f"{given.shown}: {why}"
                self._last[given.uri] = "", why

    def _is_answered(self, scheme: str) -> bool:
        return self._container.meanings.has(_symbol(scheme))

    async def _who(self, scheme: str) -> Callable[[str], Any]:
        return await self._container.resolve(_symbol(scheme), (), type(self))

    async def _text(self, who: Callable[[str], Any], uri: str) -> str:
        from kubed.config.masking.urls import _userinfo_masked

        found, shown = who(uri), _userinfo_masked(uri)
        if inspect.isawaitable(found):
            found = await found
        if isinstance(found, bytes):
            try:
                found = found.decode()
            except UnicodeDecodeError:
                raise NotFound(f"no UTF-8 text at {shown}") from None
        if not isinstance(found, str):
            made = getattr(who, "function", who)
            kind = type(found).__name__
            raise TypeError(f"{place_of(made)} gave a {kind} for {shown}, and no text")
        if not found.strip():  # as an env var that is blank
            raise NotFound(f"blank text at {shown}")
        return found

    def _unanswered(self, scheme: str) -> str:
        """That nobody answers ``scheme``, and who could. The rest of the reference is
        left out, since it may be a password that happens to look like one."""
        symbol, meanings = _symbol(scheme), self._container.meanings
        schemes = ", ".join(f"{e}://" for e in (*OWN, *meanings.labels(Reference)))
        return (
            f"nothing answers {scheme}://{meanings.changes.why(symbol)}. There is "
            f"{schemes}{meanings.left_out(symbol)}"
        )


@contextmanager
def _said_for(given: GivenReference) -> Iterator[None]:
    """Whatever goes wrong says which setting it was for. Its kind stays."""
    said = f"{given}: {given.shown}"
    try:
        yield
    except KubedError as error:
        # A copy, as others can have the same one and ask for something else.
        own = copy.copy(error)
        own.detail = "; ".join(filter(None, [error.detail, f"for {said}"]))
        raise own from error
    except Exception as error:
        error.add_note(f"For {said}")
        raise


def _symbol(scheme: str) -> Any:
    return Annotated[Reference, Label(scheme)]


def _read_here(uri: str) -> str:
    from kubed.config import Resolver
    from kubed.config.masking.urls import _userinfo_masked
    from kubed.config.references.readers import _ReadFailed

    try:
        return Resolver(os.environ, Path.cwd()).reader(uri)()
    except _ReadFailed as failed:
        raise NotFound(_userinfo_masked(failed.args[0])) from None
