"""What is behind the references of one setting, which ``References`` finds."""

from __future__ import annotations

import copy
import os
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from kubed.core import references as _core  # noqa: F401 - what it brings is there
from kubed.core.errors import KubedError, Misconfigured, Missing, NotFound
from kubed.core.serving.references import References, Unanswered

from ..references.held import Reference
from ..references.readers import _ReadFailed
from ..references.resolver import Resolver


class Behind(Resolver):
    """Reads them for whoever checks the setting, and later for its secrets.

    One that says ``each_time`` is asked whenever a secret's value is got. What any
    other gave is kept until the setting is resolved again: ``find_now`` or
    ``find`` asks those, which ``kept`` has.
    """

    def __init__(
        self, references: References, schemes: Iterable[str], given: Iterable[Reference]
    ) -> None:
        """An error when nobody answers one of them, before anybody is asked."""
        super().__init__(os.environ, Path.cwd())
        self._references = references
        self._given = {each.uri: each for each in given}
        self._answered = tuple(f"{each}://" for each in schemes)
        self._now: dict[str, Callable[[], str]] = {}
        self._found: dict[str, tuple[str, str]] = {}  # the text, or why there is none
        wrong = []
        for each in self._given.values():
            with _said_for(each):
                try:
                    self._ask_now(each.uri)
                except Unanswered as error:
                    wrong.append(f"{each}: {error}")
                except Missing as error:
                    if not error.waits:  # for what it needs, and only the first time
                        raise
        if wrong:
            hint = "a secret that is itself a URL needs references=False in its setting"
            raise Misconfigured("; ".join(wrong), detail=hint)
        self.kept = [e for uri, e in self._given.items() if uri not in self._now]

    @property
    def prefixes(self) -> tuple[str, ...]:
        return self._answered

    def reader(self, reference: str) -> Callable[[], str]:
        return partial(self._read, reference)

    def find_now(self) -> bool:
        """Asks each of those, when none of them is async or needs something that is.
        Otherwise it gives False, and ``find`` has to be waited for."""
        try:
            for each in self.kept:  # before anybody is asked
                with _said_for(each):
                    self._references.who_now(each.uri)
            for each in self.kept:
                with _said_for(each):
                    try:
                        found = self._references.get_now(each.uri), ""
                    except NotFound as error:  # which whoever reads it says
                        found = "", _why(each, error)
                    self._found[each.uri] = found
        except Missing as error:
            if not error.waits:
                raise
            return False
        return True

    async def find(self) -> None:
        """The same, and it waits. One after another, and in the task of whoever asks:
        that is how a loop is found (RULE-3)."""
        for each in self.kept:
            with _said_for(each):
                await self._references.who(each.uri)
                if self._ask_now(each.uri):
                    continue
                try:
                    self._found[each.uri] = await self._references.get(each.uri), ""
                except NotFound as error:  # which whoever reads it says
                    self._found[each.uri] = "", _why(each, error)

    def _ask_now(self, uri: str) -> bool:
        if (now := self._references.now(uri)) is not None:
            self._now[uri] = now
        return now is not None

    def _read(self, uri: str) -> str:
        if (now := self._now.get(uri)) is None:
            text, why = self._found[uri]
        else:
            with _said_for(given := self._given[uri]):
                try:
                    return now()
                except NotFound as error:
                    text, why = "", _why(given, error)
        if why:
            raise _ReadFailed(why)
        return text


def _why(given: Reference, error: NotFound) -> str:
    why = "; ".join(filter(None, [str(error), error.detail]))
    rest = given.shown.partition("://")[2]
    return why if rest in why else f"{given.shown}: {why}"


@contextmanager
def _said_for(given: Reference) -> Iterator[None]:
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
