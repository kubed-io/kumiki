"""Skills and the extension that lists them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

import sys
from importlib import import_module

from .plugins.skills import (  # noqa: F401  (re-exported)
    DIRECTORY_READ,
    ENTRY,
    INDEX_JSON,
    INDEX_MD,
    INODE_DIRECTORY,
    MANIFEST,
    META_KEY,
    SETTINGS,
    Catalogue,
    EntryOnlySkillProvider,
    Folders,
    ReadTheIndex,
    Skill,
    SkillFileResource,
    SkillsExtension,
    load_skill,
    serve,
    without_reserved,
)

__all__ = [
    "EntryOnlySkillProvider",
    "Folders",
    "ReadTheIndex",
    "Skill",
    "SkillFileResource",
    "SkillsExtension",
    "load_skill",
    "serve",
    "without_reserved",
]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".plugins.skills", __package__)
