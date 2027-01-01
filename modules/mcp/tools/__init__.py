"""Tools, resources and prompts: functions that answer a client of MCP.

``server.py`` puts them in a FastMCP server. It isn't imported here, since a command
that never serves imports the same modules as the server does.
"""

from __future__ import annotations

from .records import McpPrompt, McpResource, McpTool, prompt, resource, tool

__all__ = ["McpPrompt", "McpResource", "McpTool", "prompt", "resource", "tool"]
