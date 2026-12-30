"""A server's OpenAPI document and its routes' records, from ``kubed.mcp.serving``."""

from __future__ import annotations

import sys
from importlib import import_module

from .serving.openapi import OpenAPI, Param, tool

__all__ = ["OpenAPI", "Param", "tool"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".serving.openapi", __package__)
