"""What answers a request: one provider or extension for each kind, each reading the
request's build."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from fastmcp.prompts import Prompt
from fastmcp.resources import Resource
from fastmcp.server.extensions import MethodBinding
from fastmcp.server.providers import Provider
from fastmcp.utilities.versions import VersionSpec, version_sort_key

from ..delivery.delivery import SkillCount, _resolved
from . import skills
from .agents import Agent, AgentsExtension
from .builds import _as_listed, _named
from .rendered import _Rendered
from .reserved import _FILE_KINDS, _FILE_SCHEMES
from .rules import RulesExtension

if TYPE_CHECKING:
    from .plugins import Plugins


def _room(own: int, cap: int | None) -> int | None:
    """What the cap leaves the plugins' skills after the server's ``own``: None for no
    cap (DLV-17)."""
    return None if cap is None else max(0, cap - own)


def _count(
    own: int, plugin: int, cap: int | None, via: str, listed: frozenset[str]
) -> SkillCount:
    """How many skills the listing the mode lists skills in holds, and how many the
    cap cuts, for a server with ``own`` skills of its own and ``plugin`` from its
    plugins (DLV-11, DLV-17): ``resources/list`` under ``mcp``, ``skills/list``
    otherwise. Under ``local`` the plugins' skills are unlisted, and under ``mcp``
    without ``skills`` in ``listed`` no skill is: either way none is cut."""
    if via == "local":
        return SkillCount(own, 0)
    if via == "mcp" and "skills" not in listed:
        return SkillCount(0, 0)
    room = _room(own, cap)
    kept = plugin if room is None else min(room, plugin)
    return SkillCount(own + kept, plugin - kept)


class _Skills(skills.EntryOnlySkillProvider):
    """The server's one skills provider: the skills of the request's build, in the
    order their plugins were added."""

    def __init__(self, plugins: Plugins) -> None:
        super().__init__()
        self._plugins = plugins

    async def load_skills(self) -> dict[str, skills.Skill]:
        return dict((await self._plugins.pinned()).build.catalogue)

    def _lists_rows(self) -> bool:
        return "skills" in _resolved().listed

    def _lists_entries(self) -> bool:
        return _resolved().via == "extension"

    async def _list_resources(self) -> list[Resource]:
        # Listed only as the request lists skills (DLV-8, SKL-8); reads are not.
        if not self._lists_rows():
            return []
        # The rows are the build's, made once with it (PLUG-55); the gate above stays
        # per request. The cap keeps the first ``room`` of them, in the build's order
        # (DLV-17). Counting the room reads the request manifests, never a listing
        # (#86).
        entries = (await self._plugins.pinned()).build.entries
        return list(entries[: await self._room_left()])

    async def _list_skill_entries(self, context: Any) -> Sequence[Any]:
        # skills/list asks this, and skills/get its own _get_skill_entry, so under
        # mcp and local the plugins' skills are unlisted and still answer: it lists
        # none and builds none (DLV-9, DLV-10).
        if not self._lists_entries():
            return []
        # FastMCP gives the entries in the catalogue's order, which is the order rule
        # (DLV-17), and merges, sorts and pages after this: the cut is across the
        # whole listing.
        entries = await super()._list_skill_entries(context)
        owners = (await self._plugins.pinned()).build.owners
        return [
            entry.model_copy(update={"meta": _named(entry.meta, entry.uri, owners)})
            for entry in list(entries)[: await self._room_left()]
        ]

    async def _get_skill_entry(self, uri: str, context: Any) -> Any:
        entry = await super()._get_skill_entry(uri, context)
        if entry is None:
            return None
        owners = (await self._plugins.pinned()).build.owners
        return entry.model_copy(update={"meta": _named(entry.meta, entry.uri, owners)})

    async def _room_left(self) -> int | None:
        """How many of the plugins' skills the cap lets the listing hold, or None."""
        cap = _resolved().max
        if cap is None:
            return None
        return _room(await skills._own_count(self._plugins._server, self), cap)

    async def get_tasks(self) -> list:
        return []  # see _Prompts.get_tasks

    async def _get_resource(
        self, uri: str, version: VersionSpec | None = None
    ) -> Resource | None:
        # A rewritten build holds its indexes, rendered and rewritten when it was
        # made: one it does not hold is missing, never rendered here unrewritten.
        if uri.startswith("skill://") and skills._is_index(uri):
            build = (await self._plugins.pinned()).build
            if build.rewritten:
                return build.indexes.get(uri)
        return await super()._get_resource(uri, version)

    async def children(self, uri: str) -> list[dict] | None:
        """The children of folder ``uri`` (``skills.Folders``), or None."""
        found = await super().children(uri)
        if found is None:
            return None
        return _as_listed(found, (await self._plugins.pinned()).build.owners)


class _Prompts(Provider):
    """The server's one prompts provider: the commands of the request's build."""

    def __init__(self, plugins: Plugins) -> None:
        super().__init__()
        self._plugins = plugins

    async def _list_prompts(self) -> list[Prompt]:
        # Unlisted under local alone, and prompts/get finds every one (DLV-9, DLV-10).
        if _resolved().via == "local":
            return []
        return list((await self._plugins.pinned()).build.prompts)

    async def _get_prompt(
        self, name: str, version: VersionSpec | None = None
    ) -> Prompt | None:
        # Every prompt of the pinned build, listed or not, matched as FastMCP's
        # Provider._get_prompt matches a listed one.
        prompts = (await self._plugins.pinned()).build.prompts
        matching = [p for p in prompts if p.name == name]
        if version:
            matching = [p for p in matching if version.matches(p.version)]
        if not matching:
            return None
        return max(matching, key=version_sort_key)

    async def get_tasks(self) -> list:
        # FastMCP lists every component when a server starts, to find the ones that
        # run as background tasks. Only a tool can, and a plugin serves none, so the
        # listing would only call the view's fn() outside any request (PLUG-53).
        return []


class _Files(Provider):
    """The server's one provider of the plugins' files (PLUG-66 to PLUG-68, RUL-8):
    each prompt, agent and rule of the request's build at its address, its folders'
    children and indexes.

    A file is listed only as the request lists its kind (PLUG-67, DLV-8, DLV-18),
    which no request does for rules unless it names ``rules``; an index and a folder
    never are, and all of them read by URI alone. It answers the schemes of
    ``_FILE_KINDS`` only: ``prompt://``, ``agent://`` and ``rule://``.
    """

    def __init__(self, plugins: Plugins) -> None:
        super().__init__()
        self._plugins = plugins

    async def _list_resources(self) -> list[Resource]:
        listed = _resolved().listed
        build = (await self._plugins.pinned()).build
        return [
            material.resource
            for uri, material in build.files.items()
            if _FILE_KINDS[uri.partition("://")[0]] in listed
        ]

    async def get_tasks(self) -> list:
        return []  # see _Prompts.get_tasks

    async def _get_resource(
        self, uri: str, version: VersionSpec | None = None
    ) -> Resource | None:
        if not uri.startswith(_FILE_SCHEMES):
            return None
        build = (await self._plugins.pinned()).build
        material = build.files.get(uri)
        if material is not None:
            return material.resource
        address, queried, query = uri.partition("?")
        if queried:
            # Only a prompt's address takes a query, ?arguments= (PLUG-82): any other
            # address with one is the plain miss.
            material = build.files.get(address)
            if material is None or not isinstance(material.item, Prompt):
                return None
            rendered = _Rendered(uri=address, name=material.item.name)
            rendered._server, rendered._prompt = self._plugins._server, material.item
            rendered._sent, rendered._query = uri, query
            return rendered
        if not skills._is_index(uri):
            return None
        # A rewritten build holds its indexes, as _Skills reads a skill folder's.
        if build.rewritten:
            return build.indexes.get(uri)
        children = build.folders.get(uri.rpartition("/")[0])
        return None if children is None else skills._index_of(uri, list(children))

    async def children(self, uri: str) -> list[dict] | None:
        """The children of folder ``uri`` (``skills.Folders``), or None."""
        if not uri.startswith(_FILE_SCHEMES):
            return None
        children = (await self._plugins.pinned()).build.folders.get(uri)
        return None if children is None else copy.deepcopy(list(children))


class _Agents(AgentsExtension):
    """The server's one agents extension: the agents of the request's build.

    It also binds ``resources/directory/read`` over every provider on the server
    (``skills.Folders``), so the folders answer from the first plugin, whatever its
    plugins serve (PLUG-68), unless a Skills extension registered before it binds it
    already. It declares nothing more than the agents extension does.
    """

    def __init__(self, plugins: Plugins) -> None:
        super().__init__()
        self._plugins = plugins

    def methods(self) -> Sequence[MethodBinding]:
        return skills._with_directory_read(self, super().methods())

    async def children(self, uri: str) -> list[dict] | None:
        """The children of folder ``uri`` from the server's providers, per request."""
        return await skills._served_children(self.server, uri)

    async def _agents(self) -> tuple[Agent, ...]:
        return (await self._plugins.pinned()).build.agents

    async def _listed(self) -> Sequence[Agent]:
        # Unlisted under local; agents/get still finds each (DLV-9, DLV-10).
        if _resolved().via == "local":
            return ()
        return await self._agents()

    def clone(self) -> _Agents:
        return type(self)(self._plugins)


class _Rules(RulesExtension):
    """The server's one rules extension: the rules of the request's build (RUL-15)."""

    def __init__(self, plugins: Plugins) -> None:
        super().__init__()
        self._plugins = plugins

    async def _entries(self) -> Mapping[str, Mapping[str, Any]]:
        return (await self._plugins.pinned()).build.rules

    def clone(self) -> _Rules:
        return type(self)(self._plugins)
