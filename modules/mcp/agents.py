"""Agents and the extension that serves them, from ``kubed.mcp.plugins``."""

from __future__ import annotations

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
