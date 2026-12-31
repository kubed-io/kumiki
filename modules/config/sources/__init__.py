"""Sources: where a value comes from, and which source wins."""

from __future__ import annotations

from .file import ConfigFile, unknown_keys
from .source import Source

__all__ = ["ConfigFile", "Source", "unknown_keys"]
