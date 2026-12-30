"""Agents and the extension that serves them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

import sys
from importlib import import_module

from .plugins.agents import (  # noqa: F401  (re-exported)
    AGENT_NOT_FOUND,
    EXTENSION_ID,
    META_KEY,
    SETTINGS,
    Agent,
    AgentsExtension,
    GetAgentParams,
    complete,
    parse_agent,
    routing_hint,
    served_as,
    usable_name,
)

__all__ = ["EXTENSION_ID", "META_KEY", "Agent", "AgentsExtension", "parse_agent"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".plugins.agents", __package__)
