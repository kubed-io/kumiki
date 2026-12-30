"""Prompts from a plugin's commands, from ``kubed.mcp.plugins``."""

from __future__ import annotations

import sys
from importlib import import_module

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

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".plugins.prompts", __package__)
