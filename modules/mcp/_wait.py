"""The wait on a resource, from ``kubed.mcp.resources``: apps import it from here."""

from __future__ import annotations

from .resources.wait import WAIT_SOURCE, duration, unshared, until, wait_value

__all__ = ["WAIT_SOURCE", "duration", "unshared", "until", "wait_value"]
