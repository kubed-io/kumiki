"""Rules and the extension that serves them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

import sys
from importlib import import_module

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

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".plugins.rules", __package__)
