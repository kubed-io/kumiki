"""Serving: the MCP server of an app on the core, alone and inside ``kubed-http``, and
for ``QuickMCP`` the routes and their document, the probes, and the stop.

The folder exports nothing: its public paths are ``kubed.mcp.openapi`` and
``kubed.mcp.health``, and each loads only its own file.
"""
