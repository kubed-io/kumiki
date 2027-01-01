"""The secret that reads through a reference each time it is asked (CFG-27, CFG-28)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar, Self

from pydantic import SecretBytes, SecretStr
from pydantic import types as _pydantic_types

from ..errors.errors import ConfigError
from ..masking.urls import _userinfo_masked
from ..masking.values import _MASK
from ..sources.source import Source
from .readers import _ReadFailed

# pydantic's JSON serializer for a secret calls get_secret_value() only to ask whether
# it is empty (CFG-27). Matched by its code object, so a rename upstream fails the test
# that dumps a referenced secret to JSON, rather than reading it.
_SERIALIZER_CODE = getattr(
    getattr(_pydantic_types, "_serialize_secret_field", None), "__code__", None
)


@dataclass(frozen=True)
class Reference:
    """A value that was given as a URI: the ``path`` of the setting, where it was given,
    and the ``uri``, which stands for the value that is found there."""

    path: str
    source: Source
    # Out of the repr: with a scheme that nobody knows, it may be a password.
    uri: str = field(repr=False)

    def __str__(self) -> str:
        return f"{self.path} ({self.source})"

    @property
    def scheme(self) -> str:
        return self.uri.partition("://")[0]

    @property
    def shown(self) -> str:
        """The URI for a message, with no credentials in it."""
        return _userinfo_masked(self.uri)


class Held:
    """A reference a secret holds: it reads it, checks the text against the item's type,
    and keeps whether the last read failed (CFG-28).

    ``check`` raises ``ValueError`` with pydantic's message, never holding the text,
    when the type refuses it. ``missing`` says the last read found nothing.
    """

    def __init__(
        self,
        reference: str,
        path: str,
        item: str,
        source: Source,
        read: Callable[[], str],
        check: Callable[[str], None],
    ) -> None:
        self.reference = reference
        self.path = path
        self.item = item
        self.source = source
        self.failed = False
        self.missing = False
        # Whether the item says its reference may be missing (CFG-28).
        self.optional = False
        # While the load validates, what len() gives a reference held until the
        # start, unread: the least length its type admits (CON-6); else None.
        self.while_loading: int | None = None
        # Told of each text that was read, by who has to keep it out of a log.
        self.told: Callable[[str], None] | None = None
        self._read = read
        self._check = check

    def read(self) -> str:
        """The text, or a ``ConfigError`` worded as the load's error, without its
        indent, the reference masked as the boot line masks a URL (CFG-28)."""
        missing = False
        try:
            text = self._read()
        except _ReadFailed as failed:
            reason, missing = _userinfo_masked(failed.args[0]), failed.missing
        else:
            try:
                self._check(text)
            except ValueError as refused:
                reason = f"{_userinfo_masked(self.reference)}: {refused.args[0]}"
            else:
                self.failed = self.missing = False
                if self.told is not None:
                    self.told(text)
                return text
        self.failed, self.missing = True, missing
        raise ConfigError(f"{self.path} ({self.source}): {reason}") from None


class _Referenced:
    """What a secret behind a reference does beside its read: nothing else reads but
    ``len()``, which gives 0 when the read fails (CFG-27). It holds no text of its
    own, and a copy is itself."""

    _held: Held
    _NAME: ClassVar[str]

    def get_secret_value(self) -> str | bytes:
        raise NotImplementedError

    def _display(self) -> str | bytes:
        raise NotImplementedError

    def __len__(self) -> int:
        if self._held.while_loading is not None:
            return self._held.while_loading
        try:
            return len(self.get_secret_value())
        except ConfigError:
            return 0

    def __bool__(self) -> bool:
        return True

    def __repr__(self) -> str:
        return f"{self._NAME}({self._display()!r})"

    def __str__(self) -> str:
        return str(self._display())

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and other._held is self._held

    def __hash__(self) -> int:
        return hash((type(self), self._held))

    def __copy__(self) -> Self:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        return self


class _ReferencedStr(_Referenced, SecretStr):
    """A ``SecretStr`` behind a reference: each ``get_secret_value()`` reads it."""

    _NAME = "SecretStr"

    def __init__(self, held: Held) -> None:
        super().__init__("")
        self._held = held

    def get_secret_value(self) -> str:
        if sys._getframe(1).f_code is _SERIALIZER_CODE:
            return "*"  # the JSON dump's mask, without a read
        return self._held.read()

    def _display(self) -> str:
        return _MASK


class _ReferencedBytes(_Referenced, SecretBytes):
    """A ``SecretBytes`` behind a reference: the trimmed text's UTF-8 bytes, read on
    each ``get_secret_value()``."""

    _NAME = "SecretBytes"

    def __init__(self, held: Held) -> None:
        super().__init__(b"")
        self._held = held

    def get_secret_value(self) -> bytes:
        if sys._getframe(1).f_code is _SERIALIZER_CODE:
            return b"*"  # the JSON dump's mask, without a read
        return self._held.read().encode()

    def _display(self) -> bytes:
        return _MASK.encode()


def reference_of(secret: object) -> Reference | None:
    """What a secret of a config was given as, or ``None`` when its text was given. It
    reads nothing."""
    if not isinstance(secret, _Referenced):
        return None
    held = secret._held
    return Reference(held.path, held.source, held.reference)
