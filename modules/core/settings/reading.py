"""The reading of one setting: what its places have for it, merged, and then checked.

``kubed.config`` does that, and is only imported when one of them has something.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import Misconfigured, Miswired
from ..interfaces.setting import Setting
from ..registry.references import OWN, Reference, References
from ..serving.parsers import Parsers
from .declared import Bound, Described, done
from .definition import UNSAID
from .files import reads_with
from .make import Refused, coded, taken_apart

if TYPE_CHECKING:
    from kubed.config import Found, Key, Merged
    from kubed.config.plain.parts import Part

    from ..container import Container


def key_of(it: Bound) -> Key:
    """What reads the setting. It is made once, with the models of its classes."""
    if it.key is None:
        from .model import key_of

        try:
            it.key = key_of(it.name, it.said, it.changes)
        except Miswired:
            raise
        except (TypeError, ValueError) as error:
            raise Miswired(f"{error}. It is from {it.declared.place}") from None
    return it.key


class Known(Described):
    """What is known of a setting that was read."""

    def __init__(self, box: Container, it: Bound) -> None:
        super().__init__(it)
        self._box, self._it = box, it
        self.merged: Merged | None = None  # when something in it was a reference

    @property
    def parts(self) -> list[Part]:
        return self._it.parts

    def schema(self) -> dict[str, Any]:
        with in_a_line():
            return key_of(self._it).schema()

    async def check(self, setting: Setting[Any]) -> None:
        with in_a_line():
            key_of(self._it).set_by_code((), taken_apart(setting.value))

    async def again(self, setting: Setting[Any]) -> None:
        if self.merged is None:
            return
        from .again import ask_again

        references = await self._box.resolve(References, (), type(setting))
        await ask_again(setting, self, references)


def read(
    box: Container,
    it: Bound,
    needs: Any,
    texts: Mapping[str | int, Any],
    code: Mapping[tuple[str, ...], Any],
    file: Any,
    named: str,
) -> Any:
    """The ``Setting`` of ``it``, or what gives it once it is awaited: when something in
    it is a reference that somebody in the container answers.

    ``needs`` is what the constructors of its classes have injected, ``texts`` are those
    of its flags and words, and ``named`` is what names the ``file``."""
    about = Known(box, it)

    def finish(make: Callable[[], Any], sources: Mapping[str, Any]) -> Any:
        by = {p: s for p, s in sources.items() if s.kind != "default"}
        try:
            value = make()
        except Refused as error:
            raise it.refused(error, by) from None
        return value if value is UNSAID else done(it, value, _said(by, named), about)

    if not (texts or code or file or any(map(_in_the_environment, it.inputs))):
        made = finish(
            lambda: coded(it.said, it.changes, needs, (it.name,), checked=True), {}
        )
        if made is not UNSAID:  # and then nothing of it needed pydantic
            return made
    from .model import as_its_own

    with in_a_line():
        schemes = box.names(Reference)
        merged = key_of(it).merged(file, flags=texts, schemes=schemes, code=code)
    theirs = [each for each in merged.references if each.scheme not in OWN]
    about.merged = merged if merged.references else None

    def value_by(answer: Callable[[str], str]) -> Any:
        from kubed.config import Resolver

        # A scheme that was moved is still answered, and isn't listed.
        known = dict.fromkeys([*schemes, *(each.scheme for each in theirs)], answer)
        parsers = partial(box._now, Parsers, (), None)
        with in_a_line(), reads_with(parsers):
            found: Found = merged.resolved(Resolver(os.environ, Path.cwd(), known))
        return finish(lambda: as_its_own(found.value, needs, (it.name,)), found.sources)

    async def waited() -> Any:
        references = await box.resolve(References, (), it.declared.made)
        await references.find(theirs)
        return value_by(references.last)

    return waited() if theirs else value_by(str)  # which nothing calls


def _in_the_environment(part: Part) -> bool:
    return bool(part.env and os.environ.get(part.env, "").strip())


def _said(sources: Mapping[str, Any], named: str) -> str:
    """What set a setting, for a person."""
    said = {"file": f"the config file ({named})", "code": "code"}
    found = dict.fromkeys(
        each.name
        if each.kind in ("env", "arg")
        else f"word {each.name}"
        if each.kind == "word"
        else said.get(each.kind, str(each))
        for each in sources.values()
    )
    return ", ".join(map(str, found)) or "its default"


@contextmanager
def in_a_line() -> Iterator[None]:
    """What is wrong with a value, as an error for who runs the app."""
    from kubed.config import ConfigError

    try:
        yield
    except ConfigError as error:
        first, *wrong = str(error).splitlines()
        said = "; ".join(map(str.strip, wrong)) or first
        raise Misconfigured(said) from None
