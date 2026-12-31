"""The resolver: which connection reads a reference, by its prefix (CFG-23, CFG-26)."""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from ..errors.errors import ConfigError
from ..masking.urls import _userinfo_masked
from .readers import _env, _File, _ReadFailed

# A scheme and "://" at the start of a value (CFG-25).
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")

# The prefixes the two built-in connections answer (CFG-26).
PREFIXES = ("env://", "file://")

_NO_CONNECTION = "no connection answers this value's prefix; the prefixes are {}"


def _read_brought(read: Callable[[str], str], reference: str) -> str:
    """The text that a scheme of the caller's gives, blank being nothing (CFG-10)."""
    shown = _userinfo_masked(reference)
    try:
        text = read(reference)
    except LookupError:
        raise _ReadFailed(f"nothing at {shown}") from None
    except ConfigError as refused:
        raise _ReadFailed(f"{shown}: {refused}", missing=False) from None
    if not text.strip():
        raise _ReadFailed(f"blank text at {shown}")
    return text


class _Connection(Protocol):
    """One connection, of which only its provider's name is read."""

    @property
    def provider(self) -> str | None: ...


class _Connections(Protocol):
    """The connections a server hands in, by prefix (CON-6)."""

    @property
    def _prefixes(self) -> tuple[str, ...]: ...

    def find(self, url: str) -> _Connection | None: ...

    def _read(self, url: str) -> str:
        """The text at ``url``, or a ``_ReadFailed`` with its reason."""
        ...


class Resolver:
    """A load's connections, found by the longest prefix a reference starts with
    (CFG-23): ``env://`` reads ``environ``, ``file://`` a path against ``cwd``
    (CFG-26). ``connections`` are the server's, once it has made them (CON-6).

    ``schemes`` brings more of them, or takes the place of those two: ``{"op": read}``
    calls ``read("op://vault/item")``, which gives the text. It is called for each read,
    and a secret reads each time it is asked, so whatever is slow keeps its own cache.
    It raises ``LookupError`` when nothing is there, and ``ConfigError`` with a reason
    that may be shown. Whatever else it raises is a bug, and isn't caught.
    """

    def __init__(
        self,
        environ: Mapping[str, str],
        cwd: Path,
        schemes: Mapping[str, Callable[[str], str]] = MappingProxyType({}),
    ) -> None:
        for scheme in schemes:
            if SCHEME.fullmatch(f"{scheme}://") is None:
                raise ValueError(f"{scheme!r} isn't a scheme: write it as in 'op'")
        self._environ = environ
        self._cwd = cwd
        self._schemes = schemes
        self.connections: _Connections | None = None

    @property
    def prefixes(self) -> tuple[str, ...]:
        """The start of every reference that is read here."""
        return tuple(
            dict.fromkeys((*PREFIXES, *(f"{scheme}://" for scheme in self._schemes)))
        )

    def prefix_of(self, text: str) -> str | None:
        found = [prefix for prefix in self.prefixes if text.startswith(prefix)]
        return max(found, key=len, default=None)

    def reader(self, reference: str) -> Callable[[], str]:
        """A reader of ``reference``, raising ``_ReadFailed`` on each call that finds
        nothing. One whose prefix isn't ``env://`` or ``file://`` reads through the
        server's connections as they are at each call (CON-6)."""
        prefix = self.prefix_of(reference)
        if prefix is None:
            return functools.partial(self._read_held, reference)
        brought = self._schemes.get(prefix.removesuffix("://"))
        if brought is not None:
            return functools.partial(_read_brought, brought, reference)
        rest = reference[len(prefix) :]
        if prefix == "env://":
            return _env(self._environ, rest)
        return _File(rest, self._cwd)

    def _read_held(self, reference: str) -> str:
        """A held reference's text, through the connection that answers values at its
        prefix. Until one does, CFG-25's reason, which never names the reference, as it
        may be a password that starts with a scheme (CON-6); then the reason names it,
        masked (CFG-28)."""
        connections = self.connections
        if connections is not None:
            connection = connections.find(reference)
            if connection is not None and connection.provider is not None:
                try:
                    return connections._read(reference)
                except _ReadFailed as failed:
                    shown = _userinfo_masked(reference)
                    raise _ReadFailed(
                        f"{shown}: {failed.args[0]}", missing=failed.missing
                    ) from None
        prefixes = PREFIXES if connections is None else connections._prefixes
        raise _ReadFailed(
            _NO_CONNECTION.format(", ".join(map(_userinfo_masked, prefixes))),
            missing=False,
        )
