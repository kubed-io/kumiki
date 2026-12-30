"""The keys of the built-in sections: the ones the library that loads a config hands in,
composed before the server's own."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel

from .section import _STAMP


def _builtin_keys(builtins: Iterable[type[BaseModel]]) -> tuple[str, ...]:
    """The built-in sections' keys, in the order they are composed."""
    return tuple(vars(cls)[_STAMP] for cls in builtins)


def _check_hooks(
    keys: Iterable[object], what: str, builtins: Iterable[type[BaseModel]]
) -> frozenset[str]:
    """The keys, each checked to be a built-in's key, as a set.

    ``what`` is the argument named in the error, ``"hooks="`` or ``"hooked="``.

    Raises:
        ValueError: A key isn't a built-in's.
    """
    known = _builtin_keys(builtins)
    checked = list(keys)
    for key in checked:
        if not isinstance(key, str) or key not in known:
            raise ValueError(
                f"{what} takes a built-in's key, one of "
                f"{', '.join(repr(k) for k in known)}; got {key!r}"
            )
    return frozenset(checked)
