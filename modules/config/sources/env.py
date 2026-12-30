"""Reading env vars, and refusing the ones a config no longer reads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..sections.items import _Item
from .layers import _blank, _Layer
from .named import _named_layer
from .source import Source


def _removed_env(
    items: Sequence[_Item], environ: Mapping[str, str], removed: Mapping[str, str]
) -> list[str]:
    """One line for each removed env var that is set, not blank, and that no read
    item declares: it names the variable and what replaced it, never the value.

    ``removed`` maps each such name to what replaced it (CFG-21), and ``items`` are
    the items whose names are read, so one under a hooked key, which
    is never read, keeps no removed name.
    """
    declared = {item.env for item in items}
    return [
        f"  the environment ({Source('env', name)}): no item reads it any more; "
        f"{replacement}"
        for name, replacement in removed.items()
        if not _blank(environ.get(name)) and name not in declared
    ]


def _read_env(
    items: Sequence[_Item], environ: Mapping[str, str]
) -> tuple[_Layer, list[str]]:
    """The env layer: each item's declared env var, read by its exact name."""
    return _named_layer(
        "env",
        (
            (index, item, item.env, environ.get(item.env))
            for index, item in enumerate(items)
            if item.env is not None
        ),
    )
