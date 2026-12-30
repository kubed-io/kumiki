"""The line that lists each item not at its default."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ..masking.values import _json, _masked
from ..sections.items import _Item
from ..sections.section import Config
from ..sources.source import Source


def _boot_line(
    leaves: Iterable[_Item], loaded: Config, sources: Mapping[str, Source]
) -> str:
    """The one line a load logs: each leaf not at its default, its value and source.

    A sensitive item's value is ``***``. Every other value is the loaded one, as JSON,
    masked at runtime before it is written, so no serializer of the server's can print
    a secret.
    """
    shown: list[str] = []
    for item in leaves:
        source = sources[item.path]
        if source.kind == "default":
            continue
        if item.sensitive:
            value = "***"
        else:
            node: Any = loaded
            for attr in item.attrs:
                node = getattr(node, attr, None)
            value = _json(_masked(node))
        shown.append(f"{item.path}={value} ({source})")
    return "config: " + (", ".join(shown) if shown else "all defaults")
