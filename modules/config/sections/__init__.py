"""Sections: the settings one library declares, and their default names."""

from __future__ import annotations

from .field import Field, NoDecode, Reader
from .section import Config, config

__all__ = ["Config", "Field", "NoDecode", "Reader", "config"]
