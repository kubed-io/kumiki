"""``Source``: where one item's value came from."""

from __future__ import annotations

from typing import NamedTuple


class Source(NamedTuple):
    """Where a config item's value came from.

    ``kind`` is an open set: ``"default"``, ``"file"``, ``"env"``, ``"arg"``,
    ``"code"`` and ``"hook"`` today. ``name`` is the file's path, the env var or the
    flag, else ``None``. As a string it is the kind, then the name when there is one:
    ``default``, ``file /etc/kb.yaml``, ``env PORT``, ``arg --port``.
    """

    kind: str
    name: str | None = None

    def __str__(self) -> str:
        return self.kind if self.name is None else f"{self.kind} {self.name}"
