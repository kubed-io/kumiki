"""The settings ``transport`` and ``delivery`` of an app's MCP server."""

from __future__ import annotations

from typing import Literal

from kubed.core import setting

Transport = Literal["http", "stdio"]

TRANSPORT = setting(
    "transport",
    Transport | None,
    default=None,
    doc="What MCP is served on: http, where it is a path of the app's HTTP server, or "
    "stdio, for a client that starts the app. Unset, it is http when the app has "
    "kubed-http, and else stdio.",
)


@setting("delivery")
class DeliverySettings:
    """What a client is given that says nothing of it itself."""

    resources: str | None = setting(
        default=None,
        doc="Whether the client reads resources, on, or takes them as tools, off.",
    )
    listed: str | None = setting(
        default=None,
        doc="What resources/list shows, a comma string of skills, prompts and agents.",
    )
    via: str | None = setting(
        default=None,
        doc="How the client takes the plugins: mcp, extension or local.",
    )
    max: str | int | bool | None = setting(
        default=None,
        doc="How many skills a listing shows, a whole number or all for no cap; it "
        "counts skills only.",
    )
    show: str | None = setting(
        default=None,
        doc="Tools listed whatever the client can take, a comma string of tool names; "
        "none for none.",
    )
