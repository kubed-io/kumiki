"""The one Redis a server keeps everything on: the ``redis`` section and ``Redis``.

``RedisSettings`` holds the connection's parts and computes the secret ``url`` from
them. ``Redis`` is the container singleton that builds clients from the parts, on first
use. No ``redis`` module is imported until a client is asked for, and that needs
``kubed-mcp[store]``.
"""

from __future__ import annotations

from .server import Redis, RedisSettings

__all__ = [
    "Redis",
    "RedisSettings",
]
