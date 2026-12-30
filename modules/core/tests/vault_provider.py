"""A provider that core's and mcp's connection tests read through."""

from __future__ import annotations

from typing import Any, ClassVar

from kubed.core import Connection


class Vault:
    """A provider that counts its builds and reads, and answers from ``ANSWERS``: a
    text, or an exception to raise. A URL it doesn't hold is a ``KeyError``, which is a
    ``LookupError``."""

    ANSWERS: ClassVar[dict[str, Any]] = {}
    BUILT: ClassVar[list[Vault]] = []
    READS: ClassVar[list[tuple[Connection, str]]] = []

    def __init__(self) -> None:
        Vault.BUILT.append(self)

    def read(self, connection: Connection, url: str) -> str:
        Vault.READS.append((connection, url))
        answer = Vault.ANSWERS[url]
        if isinstance(answer, BaseException):
            raise answer
        return answer
