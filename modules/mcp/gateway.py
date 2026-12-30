"""The prefix that a gateway puts on addresses, from ``kubed.mcp.delivery``."""

from __future__ import annotations

from .delivery.gateway import SCHEMES, prefix, prefixed, unprefixed

__all__ = ["SCHEMES", "prefix", "prefixed", "unprefixed"]
