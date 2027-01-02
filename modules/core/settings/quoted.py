"""Keeping a secret out of a sentence that somebody wrote about it."""

from __future__ import annotations

from collections.abc import Iterable

_MASK = "***"
_RUN = 4  # a word that is so long and in a secret is a part of it
_LONG = 8  # and so is anything that is so long


def _unquoted(text: str, secrets: Iterable[str]) -> str:
    """``text`` without any of ``secrets``, nor of a longer part of one: an error can
    quote a half of what it couldn't take apart. A word that only has some letters in
    the same order, as ``interval`` has of ``hunter2``, stays."""
    for secret in secrets:
        if secret.strip():
            text = _without(text, secret)
    return text


def _without(text: str, secret: str) -> str:
    said, at, least = "", 0, min(_RUN, len(secret))
    while at < len(text):
        end = at
        while end < len(text) and text[at : end + 1] in secret:
            end += 1
        size = end - at
        alone = not text[at - 1 : at].isalnum() and not text[end : end + 1].isalnum()
        whole = size == len(secret) and size >= _RUN
        if size >= _LONG or whole or (size >= least and alone):
            said, at = said + _MASK, end
        else:
            said, at = said + text[at], at + 1
    return said
