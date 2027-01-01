"""What the other files of the plugin layer share: its log, its error, and what a
server may hand it to read a command or describe an agent."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from fastmcp.prompts import Prompt

from kubed.core import SetupError

if TYPE_CHECKING:
    from .manifest import Plugin

log = logging.getLogger("kubed.mcp.plugins")


class PluginError(SetupError, ValueError):
    """A plugin that is not served, and why."""


# What reads a command file (PLUG-62): ``fn(text, path, name, plugin)`` gives the
# ``Prompt`` to serve under ``name``, or the reason the command is not served.
CommandReader = Callable[[str, str, str, "Plugin"], Prompt | str]

# What adds a server's own keys to an agent's ``_meta`` (PLUG-73): ``fn(name, plugin)``
# with the agent's name in its set and the plugin as it enters the set.
AgentMeta = Callable[[str, "Plugin"], "Mapping[str, object] | None"]


def _read_command(
    reader: CommandReader, text: str, path: str, name: str, plugin: Plugin
) -> Prompt | str:
    """What ``reader`` makes of a command: the one place a reader is called.

    A raise is its reason, its message else its type's name, and a result neither a
    ``Prompt`` nor a ``str`` is a reason too. A ``Prompt`` named otherwise is served
    under ``name``, the layer's (PLUG-62).
    """
    try:
        result = reader(text, path, name, plugin)
    except Exception as exc:  # noqa: BLE001 - a server's reader fails one command, never its plugin (PLUG-62)
        return str(exc) or type(exc).__name__
    if isinstance(result, str):
        return result
    if not isinstance(result, Prompt):
        return f"command_reader returned {type(result).__name__}, not a Prompt or str"
    if result.name != name:
        return result.model_copy(update={"name": name})
    return result
