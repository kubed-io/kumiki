"""The OpenAPI document: its building, and its text as YAML and JSON."""

from __future__ import annotations

from .document import (
    ToolSchemas,
    as_json,
    as_yaml,
    build_document,
)

__all__ = [
    "ToolSchemas",
    "as_json",
    "as_yaml",
    "build_document",
]
