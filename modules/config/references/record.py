"""The record of a load's references, and the lines that list them (CFG-29)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, NamedTuple

from ..errors.errors import ConfigError
from ..masking.urls import _userinfo_masked
from ..masking.values import _mask
from .held import Held


class _Ref(NamedTuple):
    """One reference a load resolved: the path below its leaf item (decision J), the
    leaf item's path, the reference as written, and what a secret holds of it, or
    ``None`` for a value read once. ``held_until_start`` says it wasn't read at load,
    as its prefix is a connection's the server registers (CON-6)."""

    path: str
    item: str
    reference: str
    held: Held | None
    held_until_start: bool = False


class References:
    """The record of a load's references (CFG-29): each reference as written, by its
    path, in item order and then position order, and the line the server logs once
    the start has checked them, masked, or ``None`` when the config holds none.
    ``unchecked_line`` is that line with each reference held until the start as
    ``***``, for a command that never serves (CLI-4)."""

    def __init__(
        self, refs: Sequence[_Ref], line: str | None, unchecked_line: str | None
    ) -> None:
        self.refs = tuple(refs)
        self.record: Mapping[str, str] = MappingProxyType(
            {ref.path: ref.reference for ref in self.refs}
        )
        self.line = line
        self.unchecked_line = unchecked_line

    def check(self) -> list[str]:
        """Read each reference held until the start once, in item order, and give the
        error line of each that fails; one that may be missing and finds nothing gives
        none (CON-6, CFG-28). It reads, so it runs off the event loop."""
        lines: list[str] = []
        for ref in self.refs:
            if not ref.held_until_start or ref.held is None:
                continue
            try:
                ref.held.read()
            except ConfigError as exc:
                if not (ref.held.missing and ref.held.optional):
                    lines.append(f"  {exc}")
        return lines

    def health(
        self, connections: Sequence[str], registered: bool
    ) -> dict[str, Any] | None:
        """``/health``'s ``config`` (HLT-11): every registered prefix in
        ``connections``, masked, and how many references whose last read failed each
        item holds, in item order. ``None`` when the config holds no reference and the
        server has ``registered`` no connection of its own. It reads nothing: each
        ``Held`` keeps its last outcome."""
        if not self.refs and not registered:
            return None
        failed: dict[str, int] = {}
        for ref in self.refs:
            if ref.held is not None and ref.held.failed:
                failed[ref.item] = failed.get(ref.item, 0) + 1
        return {
            "connections": [_userinfo_masked(p) for p in connections],
            "failed": failed,
        }


def _references(refs: Sequence[_Ref]) -> References:
    """The record of ``refs``, with its line, each reference masked as the boot line
    masks a string (CFG-29), and the line for a command that never serves, where one
    held until the start is ``***``: until a connection answers it, it may be a
    password that starts with a scheme (CON-6)."""
    if not refs:
        return References(refs, None, None)
    shown = [f"{ref.path}={_mask(ref.reference)}" for ref in refs]
    unchecked = [
        f"{ref.path}=***" if ref.held_until_start else each
        for ref, each in zip(refs, shown, strict=True)
    ]
    return References(
        refs, "references: " + ", ".join(shown), "references: " + ", ".join(unchecked)
    )
