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


# How the value of a link variable starts, by the protocol of the Service's port.
_LINKS = ("tcp://", "udp://", "sctp://")


def _by_kubernetes(item: _Item, environ: Mapping[str, str]) -> bool:
    """Whether Kubernetes wrote the env var of ``item``, and nobody meant the setting.

    For a Service named ``redis`` each pod beside it has ``REDIS_PORT``, such as
    ``tcp://192.0.2.1:6379``, and ``REDIS_SERVICE_HOST``. A name that a setting states
    is never taken for one of those.
    """
    name = item.env or ""
    if not item.env_by_default or not name.endswith("_PORT"):
        return False
    service = f"{name.removesuffix('_PORT')}_SERVICE_HOST"
    return environ.get(name, "").startswith(_LINKS) and service in environ


def _read_env(
    items: Sequence[_Item], environ: Mapping[str, str]
) -> tuple[_Layer, list[str]]:
    """The env layer: each item's env var, read by its exact name."""
    return _named_layer(
        "env",
        (
            (index, item, item.env, environ.get(item.env))
            for index, item in enumerate(items)
            if item.env is not None and not _by_kubernetes(item, environ)
        ),
    )
