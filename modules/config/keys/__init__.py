"""Keys: one top-level key of a config, declared and read by itself."""

from __future__ import annotations

from .key import Flag, Found, Key, Merged, keys_schema
from .settings import Setting

__all__ = ["Flag", "Found", "Key", "Merged", "Setting", "keys_schema"]
