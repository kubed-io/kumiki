"""The server's config: its components' sections, its own items, and their loading.

The folder isn't named ``config``: that is the name of the decorator which ``kubed.mcp``
exports, and a folder of that name would take its place.
"""

from __future__ import annotations

from .config import LoadedConfig, config_schema, load_config

__all__ = ["LoadedConfig", "config_schema", "load_config"]
