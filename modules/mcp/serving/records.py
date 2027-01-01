"""``plugin(...)`` and ``@library``: a folder and a class that an MCP server serves.
They record something for the container, and load no FastMCP."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from kubed.core import name_of, record, service

C = TypeVar("C", bound=type)


@dataclass(frozen=True)
class McpPlugin:
    """A plugin: a folder of skills, commands and agents for a coding agent.

    It is in the container under the package of the file that names it and the folder as
    it is written there, as in ``remove(McpPlugin, "acme.billing/plugin")``.
    """

    folder: Path
    namespace: str | None


@dataclass(frozen=True)
class McpLibrary:
    """A class that lists and reads what is under a URI scheme. It is in the container
    under that, as in ``remove(McpLibrary, "flow")``, and so an app's own takes the
    place of a module's for the same scheme."""

    scheme: str
    cls: type


def plugin(folder: str | os.PathLike[str], *, namespace: str | None = None) -> None:
    """Serves a plugin, the folder ``folder`` beside the file that says this.

        mcp.plugin("plugin")

    It is for the top of a file, as ``key`` is. Its skills are read at
    ``skill://<namespace>/<skill>/SKILL.md``, and ``namespace`` is the app's name unless
    it is given. A module gives one of its own, or two that have a skill of the same
    name can't be in one app. The folder is read when the server is put together.

    One that only the config knows goes in by a hook: ``it.plugins.add(folder)`` at
    ``mcp.Assembling``.
    """
    caller = sys._getframe(1)
    if caller.f_code.co_name != "<module>":
        # It would stay for every app in the process, each time the function runs.
        raise TypeError(
            f"plugin({os.fspath(folder)!r}) is for the top of a file, and it is in "
            f"{caller.f_code.co_name}. In a hook on mcp.Assembling it is "
            "it.plugins.add(folder)"
        )
    if "://" in (written := os.fspath(folder)):
        raise ValueError(
            f"{written} is no folder. What is fetched goes in by a hook on "
            "mcp.Assembling: it.plugins.add(address), after it.plugins.add_loader(...)"
        )
    there = Path(caller.f_globals.get("__file__") or "").absolute().parent
    found = there / written
    if Path(written).is_absolute():
        try:
            written = os.path.relpath(written, there)
        except ValueError:  # it is on another drive
            written = found.name
    package = caller.f_globals.get("__package__") or ""
    label = "/".join(filter(None, (package, Path(written).as_posix())))
    record(McpPlugin(found, namespace), label, _Here(caller))


class _Here:
    """Where something was written that is no function and no class."""

    def __init__(self, caller: Any) -> None:
        self.__module__ = caller.f_globals.get("__name__", "")
        self.__qualname__ = "plugin"
        self.__firstlineno__ = caller.f_lineno


def library(cls: C) -> C:
    """Registers a resource library: a class that extends ``Library`` of
    ``kubed.mcp.resources``, and reads what is under its ``scheme``.

        @mcp.library
        class Flows(Library):
            scheme = "flow"
            def __init__(self, store: FlowStore): ...
            @item("flows/{name}")
            async def flow(self, caller, name): ...

    The container makes it when a client first reads something of it, with what it
    needs, and ``Flows`` is a need like any other. An error that it raises is answered
    as one of a tool is. One that only the config knows goes in by a hook:
    ``it.libraries.add(flows)`` at ``mcp.Assembling``.
    """
    from ..resources import Library, describe

    made: Any = cls
    if not isinstance(made, type) or not issubclass(made, Library):
        raise TypeError(f"@library takes a class that extends Library: {name_of(cls)}")
    scheme = describe(made).scheme
    service(cls)
    record(McpLibrary(scheme, cls), scheme, cls)
    return cls
