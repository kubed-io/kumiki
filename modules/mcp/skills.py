"""Skills and the extension that lists them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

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
