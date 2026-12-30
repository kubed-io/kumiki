"""Rules and the extension that serves them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

from .plugins.rules import (  # noqa: F401  (re-exported)
    EXTENSION_ID,
    GLOB_KEYS,
    META_KEY,
    TRIGGERS,
    GetRuleParams,
    Rule,
    RulesExtension,
    entry,
    parse_rule,
    rule_meta,
)

__all__ = [
    "EXTENSION_ID",
    "META_KEY",
    "TRIGGERS",
    "Rule",
    "RulesExtension",
    "entry",
    "parse_rule",
    "rule_meta",
]
