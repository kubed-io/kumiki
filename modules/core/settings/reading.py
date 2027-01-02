"""The reading of one setting: what its places have for it, merged, and then checked.

``kubed.config`` does that, and is only imported when one of them has something.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from ..registry.references import OWN, Reference, References
from .bound import Known, in_a_line, key_of
from .declared import Bound, done
from .definition import UNSAID
from .make import Refused, default_of

if TYPE_CHECKING:
    from kubed.config import Found
    from kubed.config.plain.parts import Part

    from ..container import Container


class Given(NamedTuple):
    """What its places have for one setting."""

    file: Any  # the config file, or None
    named: str  # what that is named by
    texts: Mapping[str | int, Any]  # of its flags and its words
    code: Mapping[tuple[str, ...], Any]


def read(box: Container, it: Bound, given: Given, needs: Any, asker: Any = None) -> Any:
    """The ``Setting`` of ``it``, or what gives it once it is awaited: when something in
    it is a reference that somebody in the container answers. ``needs`` is what the
    constructors of its classes have injected, and ``asker`` is who needs that."""
    about, anything = Known(box, it), given.texts or given.code or given.file
    if not (anything or any(map(_in_the_environment, it.inputs))):
        try:
            value = default_of(it.said, it.changes, needs, (it.name,))
        except Refused as error:
            raise it.refused(error, {}) from None
        if value is not UNSAID:  # and then nothing of it needed pydantic
            return done(it, value, _said({}, given), about)
    from .model import as_its_own

    with in_a_line():
        schemes = box.names(Reference)
        merged = key_of(it).merged(
            given.file, flags=given.texts, schemes=schemes, code=given.code
        )
    theirs = [each for each in merged.references if each.scheme not in OWN]
    about.merged = merged if merged.references else None

    def finish(found: Found) -> Any:
        by = {p: s for p, s in found.sources.items() if s.kind != "default"}
        try:
            return as_its_own(found.value, needs, (it.name,))
        except Refused as error:
            raise it.refused(error, by) from None

    def value_by(answer: Callable[[str], str]) -> Any:
        from kubed.config import Resolver

        # A scheme that was moved is still answered, and isn't listed.
        known = dict.fromkeys([*schemes, *(each.scheme for each in theirs)], answer)
        with in_a_line():
            found = merged.resolved(Resolver(os.environ, Path.cwd(), known))
        return done(it, finish(found), _said(found.sources, given), about)

    async def waited() -> Any:
        references = await box.resolve(References, (), asker)
        await references.find(theirs)
        return value_by(references.last)

    return waited() if theirs else value_by(str)  # which nothing calls


def _in_the_environment(part: Part) -> bool:
    return bool(part.env and os.environ.get(part.env, "").strip())


def _said(sources: Mapping[str, Any], given: Given) -> str:
    """What set a setting, for a person."""
    said = {"file": f"the config file ({given.named})", "code": "code"}
    found = dict.fromkeys(
        each.name
        if each.kind in ("env", "arg")
        else f"word {each.name}"
        if each.kind == "word"
        else said.get(each.kind, str(each))
        for each in sources.values()
        if each.kind != "default"
    )
    return ", ".join(map(str, found)) or "its default"
