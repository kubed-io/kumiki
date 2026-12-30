"""Plugins: reading one, and serving the skills, commands, agents and rules it holds.

Each name is imported on first use: the files of ``resources`` import some of this
folder's, and ``plugins`` imports some of theirs.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .plugins import (  # noqa: F401  (re-exported)
        BUILDS,
        COMPONENT_FIELDS,
        KINDS,
        LOADERS,
        MANIFEST_FILES,
        NOT_FLAT,
        NOT_STRINGS,
        ONLY_ARGUMENTS,
        AgentFile,
        AgentMeta,
        CommandReader,
        Components,
        LocalLoader,
        Plugin,
        PluginError,
        PluginLoader,
        Plugins,
        PluginSet,
        Site,
        View,
        read_plugin,
        to_mcp_form,
    )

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

# Names of ``plugins`` that ``*`` leaves out.
_UNLISTED = (
    "BUILDS",
    "COMPONENT_FIELDS",
    "KINDS",
    "MANIFEST_FILES",
    "NOT_FLAT",
    "NOT_STRINGS",
    "ONLY_ARGUMENTS",
    "Plugins",
)


# Hidden from type checkers, so an unknown name stays an error to them.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        if name not in __all__ and name not in _UNLISTED:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(import_module(".plugins", __name__), name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__, *_UNLISTED})
