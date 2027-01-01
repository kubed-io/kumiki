"""Keys: one top-level key of a config, declared and read by itself."""

from __future__ import annotations

from ..plain.parts import Part
from .key import Found, Key, Merged, keys_schema

__all__ = ["Found", "Key", "Merged", "Part", "keys_schema"]
