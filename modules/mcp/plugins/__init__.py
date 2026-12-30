"""Plugins: reading one, and serving the skills, commands, agents and rules it holds.

Each name is imported on first use: the files of ``resources`` import some of this
folder's, and this folder's files import some of theirs.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .base import AgentMeta, CommandReader, PluginError
    from .loaders import LocalLoader, PluginLoader
    from .manifest import (  # noqa: F401
        COMPONENT_FIELDS,
        KINDS,
        MANIFEST_FILES,
        AgentFile,
        Components,
        Plugin,
        read_plugin,
    )
    from .pin import View
    from .plugins import BUILDS, LOADERS, Plugins  # noqa: F401
    from .rendered import NOT_FLAT, NOT_STRINGS, ONLY_ARGUMENTS  # noqa: F401
    from .rewrite import Site, to_mcp_form
    from .sets import PluginSet

__all__ = [
    "LOADERS",
    "AgentFile",
    "AgentMeta",
    "CommandReader",
    "Components",
    "LocalLoader",
    "Plugin",
    "PluginError",
    "PluginLoader",
    "PluginSet",
    "Site",
    "View",
    "read_plugin",
    "to_mcp_form",
]

# The file each name is in, those that ``*`` leaves out included.
_FILES = {
    "AgentFile": "manifest",
    "AgentMeta": "base",
    "BUILDS": "plugins",
    "COMPONENT_FIELDS": "manifest",
    "CommandReader": "base",
    "Components": "manifest",
    "KINDS": "manifest",
    "LOADERS": "plugins",
    "LocalLoader": "loaders",
    "MANIFEST_FILES": "manifest",
    "NOT_FLAT": "rendered",
    "NOT_STRINGS": "rendered",
    "ONLY_ARGUMENTS": "rendered",
    "Plugin": "manifest",
    "PluginError": "base",
    "PluginLoader": "loaders",
    "PluginSet": "sets",
    "Plugins": "plugins",
    "Site": "rewrite",
    "View": "pin",
    "read_plugin": "manifest",
    "to_mcp_form": "rewrite",
}

# Hidden from type checkers, so an unknown name stays an error to them.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        if name not in _FILES:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(import_module(f".{_FILES[name]}", __name__), name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_FILES})
