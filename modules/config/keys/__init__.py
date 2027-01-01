"""Keys: one top-level key of a config, declared and read by itself."""

from __future__ import annotations

from .key import Flag, Found, Key, keys_schema
from .settings import Setting

__all__ = ["Flag", "Found", "Key", "Setting", "keys_schema"]
