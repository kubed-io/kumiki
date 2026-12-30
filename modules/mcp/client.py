"""The calling client, from ``kubed.mcp.delivery``."""

from __future__ import annotations

from .delivery.client import Client, Source, current  # noqa: F401  (re-exported)

__all__ = ["Client", "current"]
