"""``PluginSet``, and the clashes of addresses that refuse a plugin from one."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from . import skills
from .base import PluginError
from .builds import _folders_at
from .files import _Served
from .manifest import Plugin
from .naming import _enter, _owned

if TYPE_CHECKING:
    from .plugins import Plugins


def _within(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or lies below it, by whole ``/`` segments."""
    return path == folder or path.startswith(folder + "/")


def _nested(served: _Served, earlier: Iterable[_Served]) -> str | None:
    """Why ``served`` may not join a set holding ``earlier`` (PLUG-76), else None:
    its namespace inside a skill of an earlier plugin, or a skill of its holding an
    earlier plugin's namespace. Checked in ``earlier``'s order, the first direction
    before the second for each."""
    ns = served.plugin.namespace
    for other in earlier:
        for key in other.catalogue:
            if _within(ns, key):
                return (
                    f"namespace {ns} is inside skill {skills._root(key)} "
                    f"of plugin {other.plugin.name}"
                )
        theirs = other.plugin.namespace
        for key in served.catalogue:
            if _within(theirs, key):
                return (
                    f"skill {skills._root(key)} holds namespace {theirs} "
                    f"of plugin {other.plugin.name}"
                )
    return None


def _files_and_folders(served: _Served) -> tuple[set[str], dict[str, None]]:
    """The address of each prompt, agent and rule file ``served`` serves, and each
    folder they make, in file order (PLUG-79)."""
    files: set[str] = set()
    folders: dict[str, None] = {}
    namespace = served.plugin.namespace
    for file in (*served.prompts, *served.agents, *served.rules):
        files.add(file.uri)
        scheme = file.uri.partition("://")[0]
        for uri, _ in _folders_at(scheme, namespace, file.place):
            folders.setdefault(uri)
    return files, folders


def _clash(served: _Served, earlier: Iterable[_Served]) -> str | None:
    """Why ``served`` may not join a set holding ``earlier`` (PLUG-80), else None: a
    folder its files make at a file's address, or a file of its at a folder's, of an
    earlier plugin or its own. Checked in ``earlier``'s order, then against itself, the
    first direction before the second for each."""
    files, folders = _files_and_folders(served)
    for other in (*earlier, served):
        theirs, their_folders = (
            (files, folders) if other is served else _files_and_folders(other)
        )
        name = other.plugin.name
        for uri in folders:
            if uri in theirs:
                return f"folder {uri} is a file of plugin {name}"
        for uri in sorted(files):
            if uri in their_folders:
                return f"file {uri} is a folder of plugin {name}"
    return None


class PluginSet:
    """A set of plugins built apart from what is served, then served whole (PLUG-50).

    ``add`` reads and checks a plugin as ``add_plugin`` does and ``keep`` carries one
    the server serves now, unread. A clash is checked against the plugins in this set
    alone, so a set that leaves a plugin out may add another that serves the same
    thing. A skill URI served already refuses the plugin, and so does a namespace
    nesting with a skill (PLUG-76) or a file at a folder's address (PLUG-80). A prompt
    or an agent whose name is served is renamed or skipped instead, and one whose
    address is served skipped, decided as the plugin enters the set (PLUG-64, PLUG-66,
    PLUG-88), so each returns the plugin as it entered. A refused plugin raises and
    leaves the set unchanged. Nothing here is served until ``mcp.serve(set)``; the set
    is then a snapshot, and adding to it afterwards changes nothing served.
    """

    def __init__(self, plugins: Plugins) -> None:
        self._plugins = plugins
        self._served: list[_Served] = []
        self._owners: dict[str, str] = {}  # what is in the set -> the plugin serving it

    @property
    def plugins(self) -> tuple[Plugin, ...]:
        """The plugins in the set, in the order they were added to it."""
        return tuple(served.plugin for served in self._served)

    def add(
        self,
        address: str | os.PathLike[str],
        *,
        namespace: str | None = None,
        manifest: Mapping[str, object] | None = None,
    ) -> Plugin:
        """Reads and checks the plugin at ``address`` as ``add_plugin`` does (PLUG-2,
        PLUG-3) and adds it to the set. A refused plugin raises its ``PluginError``."""
        served = self._plugins._load(address, namespace, manifest, self._owners)
        try:
            entered = self._carry(served)
        except PluginError as exc:
            raise PluginError(
                f"plugin {served.plugin.address} is not served: {exc}"
            ) from None
        return entered.plugin

    def keep(self, plugin: Plugin) -> Plugin:
        """Carries a plugin the server serves now into the set, without reading it
        again, and returns it as it entered (PLUG-64, PLUG-88). A plugin not served now
        is a ``ValueError``; one that clashes with the set is a ``PluginError``."""
        for served in self._plugins.current:
            if served.plugin is plugin:
                break
        else:
            raise ValueError(
                f"plugin {plugin.name} is not served now: keep() carries a plugin "
                "this server serves"
            )
        try:
            entered = self._carry(served)
        except PluginError as exc:
            raise PluginError(f"plugin {plugin.address} is not served: {exc}") from None
        return entered.plugin

    def _carry(self, served: _Served) -> _Served:
        """Adds ``served`` to the set as it enters it, and returns that: refused whole
        when a skill of it is owned already, or when its namespace and a skill of the
        set nest (PLUG-76), its prompts and agents named and addressed by the set
        (PLUG-88, PLUG-64, PLUG-66), and refused when a file and a folder of it and the
        set, or of its own, share an address (PLUG-80)."""
        for uri in served.plugin.skills:
            if (owner := self._owners.get(uri)) is not None:
                raise PluginError(f"{uri} is already served by plugin {owner}")
        if (reason := _nested(served, self._served)) is not None:
            raise PluginError(reason)
        entered = _enter(served, self._owners, self._plugins._agent_meta)
        # Its files as they enter: one the set skips or renames makes no folder.
        if (reason := _clash(entered, self._served)) is not None:
            raise PluginError(reason)
        self._owners.update(_owned(entered))
        self._served.append(entered)
        return entered
