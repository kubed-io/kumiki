"""The settings of the key ``delivery``, those of ``DeliverySettings``.

They are said again because that class takes pydantic, which an app with no use for them
would load for each command. A test holds the two together.
"""

from __future__ import annotations

from typing import Any

from kubed.core import Setting


def _setting(name: str, type: Any, doc: str) -> Setting:
    env, arg = f"DELIVERY_{name.upper()}", f"--delivery-{name}"
    return Setting(f"delivery.{name}", type, env, arg, doc, None)


DELIVERY = (
    _setting(
        "resources",
        str | None,
        "Whether the client reads resources, on, or takes them as tools, off.",
    ),
    _setting(
        "listed",
        str | None,
        "What resources/list shows, a comma string of skills, prompts and agents.",
    ),
    _setting(
        "via",
        str | None,
        "How the client takes the plugins: mcp, extension or local.",
    ),
    _setting(
        "max",
        str | int | None,
        "How many skills a listing shows, a whole number or all for no cap; it counts "
        "skills only.",
    ),
    _setting(
        "show",
        str | None,
        "Tools listed whatever the client can take, a comma string of tool names; none "
        "for none.",
    ),
)
