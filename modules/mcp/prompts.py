"""Prompts from a plugin's commands, from ``kubed.mcp.plugins``."""

from __future__ import annotations

from .plugins.prompts import (  # noqa: F401  (re-exported)
    INVOCATION_KEYS,
    META_KEY,
    PLACEHOLDER,
    FilePrompt,
    index_meta,
    load_prompt,
    parse_prompt,
    read_command,
    split_frontmatter,
)

__all__ = [
    "INVOCATION_KEYS",
    "META_KEY",
    "FilePrompt",
    "index_meta",
    "load_prompt",
    "read_command",
]
