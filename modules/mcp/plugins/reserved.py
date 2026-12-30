"""The schemes and tool names a server with a plugin leaves to the plugin layer, and
the search for one the server took for itself."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from fastmcp import FastMCP
from fastmcp.resources import Resource, ResourceTemplate
from fastmcp.tools import Tool

from ..resources.tools import TOOL_NAMES
from .base import log

# The schemes of the plugins' files, reserved in a server that has a plugin (PLUG-72).
# Each scheme maps to its kind: the word X-MCP-Listed takes, and a folder's description
# uses (PLUG-77). ``rule`` is reserved from the start.
_FILE_KINDS: Mapping[str, str] = MappingProxyType(
    {"prompt": "prompts", "agent": "agents", "rule": "rules"}
)
_FILE_SCHEMES = tuple(f"{scheme}://" for scheme in _FILE_KINDS)
# "prompt://, agent:// and rule://", as both of PLUG-72's messages name them.
_RESERVED_TEXT = f"{', '.join(_FILE_SCHEMES[:-1])} and {_FILE_SCHEMES[-1]}"


def _reserved(uri: object) -> bool:
    """Whether ``uri``, a URI or a URI template, is under a reserved scheme, compared
    in lowercase and with the whitespace FastMCP drops stripped (PLUG-72). Anything
    but a string is not: FastMCP refuses it on its own terms."""
    if not isinstance(uri, str):
        return False
    scheme, sep, _ = uri.strip().partition("://")
    return bool(sep) and scheme.lower() in _FILE_KINDS


def _own_resource(
    server: FastMCP, matches: Callable[[str], bool], rule: str
) -> str | None:
    """The URI or URI template of the server's first own resource or template whose
    string ``matches``, or None. Read synchronously: ``add_plugin`` and ``add_library``
    are sync, and are called inside running event loops. Without a store to read it
    warns that the server's own resources are not checked against ``rule``."""
    # FastMCP lists a provider's components only by awaiting, and has no public sync
    # read. This is the one place quick-mcp touches LocalProvider's private store.
    components = getattr(server.local_provider, "_components", None)
    if components is None:
        log.warning(
            "FastMCP's LocalProvider has no _components: the server's own resources "
            "are not checked against %s",
            rule,
        )
        return None
    for component in components.values():
        if isinstance(component, Resource):
            uri = str(component.uri)
        elif isinstance(component, ResourceTemplate):
            uri = component.uri_template
        else:
            continue
        if matches(uri):
            return uri
    return None


def _own_reserved(server: FastMCP) -> str | None:
    """The URI or URI template of the server's first own resource or template under a
    reserved scheme, or None (PLUG-72)."""
    return _own_resource(server, _reserved, f"{_RESERVED_TEXT} (PLUG-72)")


def _own_tool(server: FastMCP) -> str | None:
    """The name of the server's first own tool that the plugin layer serves itself
    (DLV-7), or None. Read as ``_own_reserved`` reads the server's resources."""
    components = getattr(server.local_provider, "_components", None)
    if components is None:
        log.warning(
            "FastMCP's LocalProvider has no _components: the server's own tools are "
            "not checked against %s (DLV-7)",
            " and ".join(TOOL_NAMES),
        )
        return None
    for component in components.values():
        if isinstance(component, Tool) and component.name in TOOL_NAMES:
            return component.name
    return None


def _serves_itself(name: str) -> str:
    """Why the server's own ``name`` is refused, as both of DLV-7's messages say it."""
    return (
        f"a server with a plugin or a library serves {name} itself, over every "
        "resource (DLV-6)"
    )
