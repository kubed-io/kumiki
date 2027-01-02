"""Asking again for the secrets of a setting that were given as references."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kubed.core.errors import Misconfigured
from kubed.core.interfaces.setting import Setting
from kubed.core.registry.references import OWN, References
from kubed.core.settings.walk import secrets_in

if TYPE_CHECKING:
    from .reading import Known


async def ask_again(
    setting: Setting[Any], about: Known, references: References
) -> None:
    """A ``SecretStr`` gives its new text from then on, whoever has it. A secret of
    another type can't change, so the setting has a new one in its place."""
    from .. import ConfigError, Resolver, reference_of
    from .reading import answers, in_a_line

    merged = about.merged
    assert merged is not None
    theirs = [each for each in merged.references if each.scheme not in OWN]
    await references.find(theirs)
    for secret in secrets_in(setting._value, about.hidden):
        if reference_of(secret) is None:
            continue
        try:
            secret.get_secret_value()
        except ConfigError as error:
            if not (secret._held.missing and secret._held.optional):
                raise Misconfigured(str(error)) from None
    given = [each.path for each in merged.references]
    groups = {each.path.rpartition(".")[0] for each in about.parts}
    plain = [
        each.path
        for each in about.parts
        if each.sensitive
        and each.path not in groups
        and any(_is_in(path, each.path) for path in given)
        and reference_of(_at(setting._value, each.path)) is None
    ]
    if not plain:
        return
    known = {each.scheme: answers(references) for each in theirs}
    with in_a_line():
        found = merged.resolved(Resolver(os.environ, Path.cwd(), known))
    for path in plain:
        above, _, name = path.rpartition(".")
        new = _at(found.value, path)
        if not above:
            setting._value = new
        elif (holder := _at(setting._value, above)) is not None:
            setattr(holder, name, new)


def _is_in(path: str, part: str) -> bool:
    return path == part or path.startswith((f"{part}.", f"{part}["))


def _at(value: Any, path: str) -> Any:
    """What is at ``path``, which begins with the setting's own name, in ``value``: an
    object of a class of settings, or the model behind it."""
    for name in path.split(".")[1:]:
        value = getattr(value, f"its_{name}", None) or getattr(value, name, None)
    return value
