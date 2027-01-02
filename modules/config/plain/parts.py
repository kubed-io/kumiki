"""``Part``: one value that a setting is made of, and what there is to say of it."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any, Literal, NamedTuple

from .annotations import _is_switch, _kind


class Part(NamedTuple):
    """One value that a setting is made of, and the names that set it.

    ``path`` is its place in the config, such as ``redis.url``, and ``type`` what it is
    there. ``env`` or ``arg`` is ``None`` when it has none, and ``kind`` says how its
    flag is written: ``"value"`` with one value after it, ``"switch"`` alone, and
    ``"repeated"`` once for each value. ``default`` is for a person to read: it is
    ``None`` when it could show a secret or is only made when it is read, and a URL in
    it has no credentials. ``required`` is one that has none at all. ``word`` is the
    number of the word on the line that sets it, in place of a flag, ``file`` whether
    the config file can, and ``sensitive`` whether it is a secret, or has one in it.
    ``short`` is another way to write its flag, with one letter.
    """

    path: str
    type: Any
    env: str | None
    arg: str | None
    kind: Literal["value", "switch", "repeated"]
    doc: str | None
    default: Any = None
    required: bool = False
    word: int | None = None
    file: bool = True
    sensitive: bool = False
    short: str | None = None

    def ways(self) -> str:
        """All that can set it, for a person: ``HOST, --host, or host in the config
        file``."""
        return _ways(self.path, self.env, self.arg, self.word, self.file)


def _ways(
    path: str, env: str | None, arg: str | None, word: int | None, file: bool
) -> str:
    above, _, name = path.rpartition(".")
    under = f" under {above}" if above else ""
    ways = (env, arg, word and f"word {word} of the line")
    said = [str(way) for way in ways if way]
    said += [f"{name}{under} in the config file"] if file else []
    if len(said) < 3:
        return " or ".join(said)
    return f"{', '.join(said[:-1])}, or {said[-1]}"


def _flag_kind(
    annotation: object, *, as_text: bool = False
) -> Literal["value", "switch", "repeated"]:
    """How the flag of an ``annotation`` is written. ``as_text`` is for one that takes
    a text, whatever becomes of it."""
    if as_text:
        return "value"
    if _kind(annotation) == "array":
        return "repeated"
    return "switch" if _is_switch(annotation) else "value"


def _shown(value: Any) -> Any:
    """``value``, or ``None`` when it holds an object, which may have a secret in it."""
    if isinstance(value, str):
        if all(part.isalnum() for part in value.split(".")):  # as most are
            return value
        from ..masking.urls import _userinfo_masked

        masked = _userinfo_masked(value)
        return value if masked == value else masked  # an enum stays one
    model = getattr(sys.modules.get("pydantic"), "BaseModel", Mapping)
    if isinstance(value, (model, Mapping)):
        return None
    if isinstance(value, (list, tuple, set, frozenset)):
        shown = [_shown(each) for each in value]
        return None if None in shown else type(value)(shown)
    return value
