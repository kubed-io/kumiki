"""kubed-mcp: an opinionated platform on top of FastMCP.

``QuickMCP`` builds the server, its container builds what the tools use, and
``Inject[T]`` hands it to them. The rest of this namespace is the FastMCP a tool author
touches, re-exported as the same objects, so ``isinstance`` and pydantic keep working.
``@tool``, ``@resource`` and ``@prompt`` register a function with the container of
``kubed.core``, whose command ``serve`` answers with them once ``module.py`` is loaded,
and ``put_in`` puts what counts there in any FastMCP server. ``plugin`` and
``@library`` do the same for a folder for coding agents and for what is under a URI
scheme of the app's own.
Protocol plumbing is in ``kubed.mcp.protocol``, auth in ``kubed.mcp.auth`` and the
request's headers and query in ``kubed.mcp.request``.

Each public name but ``__version__`` is imported on first use, so an app pays for
nothing it doesn't use. A config module can declare its sections and components, and
write their schema, without loading FastMCP.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastmcp.dependencies import Depends
    from fastmcp.exceptions import (
        FastMCPError,
        NotFoundError,
        PromptError,
        ResourceError,
        ToolError,
        ValidationError,
    )
    from fastmcp.prompts import Prompt, PromptArgument
    from fastmcp.resources import (
        Resource,
        ResourceContent,
        ResourceResult,
        ResourceTemplate,
        TextResource,
    )
    from fastmcp.server.context import Context
    from fastmcp.server.middleware import Middleware
    from fastmcp.tools import ToolResult
    from fastmcp.utilities.types import Image
    from mcp_types import TextContent

    from kubed.config import Config, ConfigError, Field, NoDecode, Source, config

    from .app import QuickMCP
    from .cli.cli import Cli, Command, Refused
    from .components.builtins import (
        DeliverySettings,
        ServerSettings,
        StoreSettings,
    )
    from .components.components import Component, Readiness
    from .container.connections import Connection, ConnectionProvider, Connections
    from .container.inject import Inject, lookup
    from .delivery.delivery import Delivery
    from .logs import LoggingSettings, Logs
    from .redis import RedisSettings
    from .serving.assembling import Assembling as Assembling
    from .serving.folders import Plugins as Plugins
    from .serving.parts import McpInstructions as McpInstructions
    from .serving.parts import McpMiddleware as McpMiddleware
    from .serving.parts import instructions as instructions
    from .serving.parts import middleware as middleware
    from .serving.records import McpLibrary as McpLibrary
    from .serving.records import McpPlugin as McpPlugin
    from .serving.records import library as library
    from .serving.records import plugin as plugin
    from .settings.config import LoadedConfig, config_schema, load_config
    from .telemetry import TelemetrySettings
    from .tools.records import McpPrompt as McpPrompt
    from .tools.records import McpResource as McpResource
    from .tools.records import McpTool as McpTool
    from .tools.records import prompt as prompt
    from .tools.records import resource as resource
    from .tools.records import tool as tool
    from .tools.server import put_in as put_in

__version__ = version("kubed-mcp")

__all__ = [
    "Cli",
    "Command",
    "Component",
    "Config",
    "ConfigError",
    "Connection",
    "ConnectionProvider",
    "Connections",
    "Context",
    "Delivery",
    "DeliverySettings",
    "Depends",
    "FastMCPError",
    "Field",
    "Image",
    "Inject",
    "LoadedConfig",
    "LoggingSettings",
    "Logs",
    "Middleware",
    "NoDecode",
    "NotFoundError",
    "Prompt",
    "PromptArgument",
    "PromptError",
    "QuickMCP",
    "Readiness",
    "RedisSettings",
    "Refused",
    "Resource",
    "ResourceContent",
    "ResourceError",
    "ResourceResult",
    "ResourceTemplate",
    "ServerSettings",
    "Source",
    "StoreSettings",
    "TelemetrySettings",
    "TextContent",
    "TextResource",
    "ToolError",
    "ToolResult",
    "ValidationError",
    "config",
    "config_schema",
    "load_config",
    "lookup",
]

# The module each name is imported from. What is for an app on ``kubed.core`` isn't in
# ``__all__``, so that ``import *`` gives an app on ``QuickMCP`` what it always gave.
_LAZY: dict[str, str] = {
    "Assembling": ".serving.assembling",
    "Cli": ".cli",
    "Command": ".cli",
    "Component": ".components.components",
    "Config": "kubed.config",
    "ConfigError": "kubed.config",
    "Connection": ".container.connections",
    "ConnectionProvider": ".container.connections",
    "Connections": ".container.connections",
    "Context": "fastmcp.server.context",
    "Delivery": ".delivery",
    "DeliverySettings": ".components.builtins",
    "Depends": "fastmcp.dependencies",
    "FastMCPError": "fastmcp.exceptions",
    "Field": "kubed.config",
    "Image": "fastmcp.utilities.types",
    "Inject": ".inject",
    "LoadedConfig": ".settings.config",
    "LoggingSettings": ".logs",
    "Logs": ".logs",
    "McpInstructions": ".serving.parts",
    "McpLibrary": ".serving.records",
    "McpMiddleware": ".serving.parts",
    "McpPlugin": ".serving.records",
    "McpPrompt": ".tools",
    "McpResource": ".tools",
    "McpTool": ".tools",
    "Middleware": "fastmcp.server.middleware",
    "NoDecode": "kubed.config",
    "NotFoundError": "fastmcp.exceptions",
    "Plugins": ".serving.folders",
    "Prompt": "fastmcp.prompts",
    "PromptArgument": "fastmcp.prompts",
    "PromptError": "fastmcp.exceptions",
    "QuickMCP": ".app",
    "Readiness": ".components.components",
    "RedisSettings": ".redis",
    "Refused": ".cli",
    "Resource": "fastmcp.resources",
    "ResourceContent": "fastmcp.resources",
    "ResourceError": "fastmcp.exceptions",
    "ResourceResult": "fastmcp.resources",
    "ResourceTemplate": "fastmcp.resources",
    "ServerSettings": ".components.builtins",
    "Source": "kubed.config",
    "StoreSettings": ".components.builtins",
    "TelemetrySettings": ".telemetry",
    "TextContent": "mcp_types",
    "TextResource": "fastmcp.resources",
    "ToolError": "fastmcp.exceptions",
    "ToolResult": "fastmcp.tools",
    "ValidationError": "fastmcp.exceptions",
    "config": "kubed.config",
    "config_schema": ".settings.config",
    "instructions": ".serving.parts",
    "library": ".serving.records",
    "load_config": ".settings.config",
    "lookup": ".inject",
    "middleware": ".serving.parts",
    "plugin": ".serving.records",
    "prompt": ".tools",
    "put_in": ".tools.server",
    "resource": ".tools",
    "tool": ".tools",
}


# What ``import kubed.mcp`` alone gives as attributes, and the import that fills each.
_MODULES: dict[str, str] = {
    "components": ".components.builtins",
    "logs": ".logs",
    "redis": ".redis",
    "settings": ".settings.config",
    "telemetry": ".telemetry",
}


# Hidden from type checkers, so an unknown name stays an error to them.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        if name in _MODULES:
            import_module(_MODULES[name], __name__)
            return globals()[name]
        module = _LAZY.get(name)
        if module is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(import_module(module, __name__), name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY))
