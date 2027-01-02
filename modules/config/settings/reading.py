"""The reading of one setting: what its places have for it, merged, and then checked.

``kubed.config`` does that, and is only imported when one of them has something.
"""

from __future__ import annotations

import os
import typing
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from kubed.core.errors import Misconfigured
from kubed.core.interfaces.setting import Setting
from kubed.core.serving.parsers import Parsers
from kubed.core.serving.references import References
from kubed.core.settings.declared import Described, done
from kubed.core.settings.definition import UNSAID
from kubed.core.settings.fields import Said, is_secret
from kubed.core.settings.files import reads_with
from kubed.core.settings.make import Refused, coded, taken_apart

from ..plain.annotations import _members, _strip
from .parts import Reads

if TYPE_CHECKING:
    from kubed.core.container import Container

    from .. import Found, Merged
    from ..plain.parts import Part
    from .behind import Behind


class Known(Described):
    """What is known of a setting that was read."""

    def __init__(self, reads: Reads) -> None:
        super().__init__(reads.it)
        self._reads = reads
        # When something in it was a reference.
        self.merged: Merged | None = None
        self.behind: Behind | None = None

    @property
    def parts(self) -> list[Part]:
        return self._reads.parts

    def schema(self) -> dict[str, Any]:
        with in_a_line():
            return self._reads.key.schema()

    async def check(self, setting: Setting[Any]) -> None:
        with in_a_line():
            self._reads.key.set_by_code((), taken_apart(setting.value))

    async def again(self, setting: Setting[Any]) -> None:
        if self.behind is not None:
            from .again import ask_again

            await ask_again(setting, self)


def read(
    box: Container,
    reads: Reads,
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
    about, it = Known(reads), reads.it

    def finish(make: Callable[[], Any], sources: Mapping[str, Any]) -> Any:
        by = {p: s for p, s in sources.items() if s.kind != "default"}
        try:
            value = make()
        except Refused as error:
            raise it.refused(error, by) from None
        return value if value is UNSAID else done(it, value, _said(by, named), about)

    if not (texts or code or file or any(map(_in_the_environment, reads.inputs))):
        made = finish(
            lambda: coded(it.said, it.changes, needs, (it.name,), stays=_is_free), {}
        )
        if made is not UNSAID:  # and then nothing of it needed pydantic
            return made
    from .behind import Behind
    from .model import as_its_own

    with in_a_line():
        references = box._now(References, (), None)
        schemes = references.list()
        merged = reads.key.merged(
            file, flags=texts, schemes=schemes, alone=True, code=code
        )
    behind = Behind(references, schemes, merged.references)
    if merged.references:
        about.merged, about.behind = merged, behind

    def value() -> Any:
        parsers = partial(box._now, Parsers, (), None)
        with in_a_line(), reads_with(parsers):
            found: Found = merged.resolved(behind)
        return finish(lambda: as_its_own(found.value, needs, (it.name,)), found.sources)

    async def waited() -> Any:
        await behind.find()
        return value()

    return value() if behind.find_now() else waited()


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
    from .. import ConfigError

    try:
        yield
    except ConfigError as error:
        first, *wrong = str(error).splitlines()
        said = "; ".join(map(str.strip, wrong)) or first
        raise Misconfigured(said) from None


def _is_free(value: Any, said: Said) -> bool:
    """Whether nothing of a default has to be checked. None is a reference, which
    pydantic's side says."""
    may_be_one = is_secret(said) or said.how.get("references")
    is_one = may_be_one and isinstance(value, str) and "://" in value
    return not (set(said.how) - _FREE or is_one) and _is_of(value, said.type)


_FREE = frozenset(
    ("default", "make", "doc", "env", "arg", "file", "read", "sensitive", "references")
)
_PLAIN = (str, int, float, bool, bytes, type(None))


def _is_of(value: Any, kind: Any) -> bool:
    """Whether ``value`` is plainly of the type ``kind``. What isn't plain is for
    pydantic to say."""
    kind = _strip(kind)
    if typing.get_origin(kind) is typing.Literal:
        return type(value) in _PLAIN and any(
            value == each and type(value) is type(each)
            for each in typing.get_args(kind)
        )
    if _members(kind) is not None:
        return any(_is_of(value, each) for each in typing.get_args(kind))
    if kind is None or kind is type(None):
        return value is None
    if kind in _PLAIN:
        return type(value) is kind or (kind is float and type(value) is int)
    origin, args = typing.get_origin(kind) or kind, typing.get_args(kind)
    if type(value) is not origin:
        return False
    if origin is dict:
        keys, its = args or (str, None)
        return not value or all(
            _is_of(k, keys) and (not args or _is_of(v, its)) for k, v in value.items()
        )
    if origin in (list, set, frozenset):
        return not value or (bool(args) and all(_is_of(v, args[0]) for v in value))
    return False
