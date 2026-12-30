"""A server's OpenAPI document and its routes' records, from ``kubed.mcp.serving``."""

from __future__ import annotations

from .serving.openapi import OpenAPI, Param, tool

__all__ = ["OpenAPI", "Param", "tool"]
