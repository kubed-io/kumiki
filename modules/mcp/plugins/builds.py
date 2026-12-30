"""A build: what one view of the plugins serves, its files, folders and owners, and what
a read of it is labelled with in telemetry."""

from __future__ import annotations

import copy
from collections import OrderedDict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

import anyio
from fastmcp.prompts import Prompt
from fastmcp.resources import TextResource

from . import skills
from .agents import META_KEY, Agent
from .agents import _strings as _names
from .files import _File, _file_uri, _joined, _Served
from .manifest import Plugin, _text
from .prompts import index_meta
from .reserved import _FILE_KINDS
from .rewrite import qualified_skill
from .rules import Rule, rule_meta
from .rules import entry as rule_entry

# A build key, made by Plugins._key alone.
_Key = tuple[Hashable, ...]


class _FileResource(TextResource):
    """A prompt's, agent's or rule's file whose row is its ``_meta`` alone, wherever
    it is listed: FastMCP's ``get_meta`` would add a ``fastmcp`` key to it (PLUG-68)."""

    def to_mcp_resource(self, **overrides: Any):
        return super().to_mcp_resource(**{"_meta": self.meta, **overrides})


@dataclass(frozen=True)
class _Material:
    """One prompt, agent or rule file as a build serves it (PLUG-66): ``text`` what it
    reads as, ``resource`` what a read of its address gives, and ``row`` that resource's
    wire form, its row in its folder (PLUG-68)."""

    served: _Served
    file: _File
    text: str
    resource: _FileResource
    row: Mapping[str, Any]
    item: Prompt | Agent | Rule | None = None  # as built, which ``file.item`` is not


def _material(
    served: _Served, file: _File, item: Prompt | Agent | Rule, text: str
) -> _Material:
    """``file`` as a build serves it, ``item`` its prompt, agent or rule as built and
    ``text`` what it reads as: the one place its resource, and so its row, is made.

    The resource's ``_meta`` is what registers it (PLUG-69, PLUG-70, RUL-10): a
    prompt's ``io.kubed/prompt``, a rule's ``io.kubed/rule``, or everything
    ``agents/get`` gives as an agent's ``_meta``, its served name and its address
    added to ``io.kubed/agent`` (PLUG-85). The row is that alone:
    ``to_mcp_resource(_meta=...)`` leaves out the ``fastmcp`` key FastMCP's
    ``get_meta`` always adds, and the tests that compare a row's whole ``_meta`` guard
    that override.
    """
    if isinstance(item, Rule):
        description = item.description
        meta = rule_meta(item)
    elif isinstance(item, Agent):
        description = _text(item.card.get("description"))
        meta = copy.deepcopy(item.detail["_meta"])
        meta[META_KEY] = {"name": item.name, **meta[META_KEY]}
    else:
        description = item.description
        meta = index_meta(item, text, file.uri)
    resource = _FileResource(
        uri=file.uri,
        name=item.name,
        description=description,
        mime_type="text/markdown",
        text=text,
        meta=meta,
    )
    row = skills._wire(resource.to_mcp_resource())
    return _Material(served, file, text, resource, row, item)


def _addressed_prompt(prompt: Prompt, uri: str, text: str) -> Prompt:
    """``prompt``, read from ``text`` at ``uri``, as it is served: its ``_meta`` gains
    the ``io.kubed/prompt`` its file's row has, its address included, beside any meta
    of its own (PLUG-85)."""
    meta = {**(prompt.meta or {}), **index_meta(prompt, text, uri)}
    return prompt.model_copy(update={"meta": meta})


def _served_prompt(prompt: Prompt, name: str, uri: str, text: str) -> Prompt:
    """``prompt``, read from ``text``, as its set serves it: under ``name``, at ``uri``
    (PLUG-88)."""
    if prompt.name != name:
        prompt = prompt.model_copy(update={"name": name})
    return _addressed_prompt(prompt, uri, text)


def _addressed_agent(agent: Agent, uri: str) -> Agent:
    """``agent`` as it is served at ``uri``: its card's ``_meta["io.kubed/agent"]`` is
    its address, and its definition's gains it (PLUG-85)."""
    card = copy.deepcopy(agent.card)
    detail = copy.deepcopy(agent.detail)
    card["_meta"] = {META_KEY: {"uri": uri}}
    detail.setdefault("_meta", {}).setdefault(META_KEY, {})["uri"] = uri
    return Agent(name=agent.name, card=card, detail=detail)


def _linked(
    served: _Served,
    file: _File,
    item: Prompt | Agent | Rule,
    admitted: tuple[Plugin, ...],
) -> Prompt | Agent | Rule:
    """``item``, an agent served from ``file``, its ``_meta["io.kubed/agent"]``
    ``skills`` resolved for one build (PLUG-33): each name in the ``skills`` of the
    file as read, before any rewriter, as a skill of its own plugin or as
    ``<plugin>:<skill>`` among the ``admitted`` plugins. ``item`` itself when that is
    what it holds already, or when it is not an agent."""
    if not isinstance(item, Agent):
        return item
    read = file.item.detail["_meta"][META_KEY]["frontmatter"]
    found: dict[str, str] = {}
    for name in _names(read.get("skills")):
        uri = served.by_name.get(name) or qualified_skill(admitted, name)
        if uri is not None:
            found[name] = uri
    if item.detail["_meta"][META_KEY]["skills"] == found:
        return item
    detail = copy.deepcopy(item.detail)
    detail["_meta"][META_KEY]["skills"] = found
    return Agent(name=item.name, card=item.card, detail=detail)


def _as_served(file: _File, text: str | None) -> str:
    """What ``file`` reads as: the bytes read unless a build changed its text (None)."""
    return file.data.decode("utf-8") if text is None else text


def _folders_in(material: _Material) -> tuple[str, str, list[tuple[str, int]]]:
    """The scheme and namespace of ``material``'s file, and each folder above it as its
    URI and its depth below the namespace, from the first segment down (PLUG-68,
    PLUG-79): a leading part of the namespace has a negative depth, the namespace's own
    folder 0."""
    file = material.file
    scheme = file.uri.partition("://")[0]
    namespace = material.served.plugin.namespace
    return scheme, namespace, _folders_at(scheme, namespace, file.place)


def _folders_at(
    scheme: str, namespace: str, place: Sequence[str]
) -> list[tuple[str, int]]:
    """Each folder above a file at ``place`` under ``namespace``, as ``_folders_in``
    gives them."""
    segments = namespace.split("/")
    leading = [
        (_file_uri(scheme, "/".join(segments[:n]), ()), n - len(segments))
        for n in range(1, len(segments))
    ]
    folders = [
        (_file_uri(scheme, namespace, place[:depth]), depth)
        for depth in range(len(place))
    ]
    return leading + folders


def _read_place(material: _Material) -> tuple[str, ...]:
    """The place ``material``'s file was read at: its own, unless it is a prompt or an
    agent its set renamed (PLUG-88, PLUG-64), whose address is its served name's."""
    file, served = material.file, material.served
    if isinstance(file.item, Rule) or file.item.name == file.read_name:
        return file.place
    agent = isinstance(file.item, Agent)
    read = served.read_agents if agent else served.read_prompts
    return next(f for f in read if f.path == file.path).place


def _folder_rows(materials: Iterable[_Material]) -> dict[str, tuple[dict, ...]]:
    """Each folder of ``materials``, as its children's rows sorted by URI (PLUG-68,
    PLUG-79, PLUG-80).

    A folder is every one a file sits in, from the first segment of its namespace
    down, and each is a row in the folder above it, named by its path below the
    scheme. A folder inside a namespace is described as a folder in that namespace,
    the first plugin's when two share it; a leading part above every namespace it
    holds, as a folder in its own path.
    """
    rows: dict[str, dict] = {}  # each folder's own row
    leading: dict[str, dict] = {}  # each leading part's row, unless a folder inside
    children: dict[str, dict[str, dict]] = {}  # folder -> child URI -> row
    for material in materials:
        file = material.file
        scheme, namespace, folders = _folders_in(material)
        kind = _FILE_KINDS[scheme]
        for uri, depth in folders:
            children.setdefault(uri, {})
            if depth < 0:
                name = "/".join(namespace.split("/")[:depth])
                leading.setdefault(
                    uri, skills._folder(uri, name, f"A folder of {kind} in {name}")
                )
            elif uri not in rows:
                name = _joined(namespace, *file.place[:depth])
                rows[uri] = skills._folder(
                    uri, name, f"A folder of {kind} in {namespace}"
                )
        parent = file.uri.rpartition("/")[0]
        children[parent].setdefault(file.uri, dict(material.row))
    for uri, row in {**leading, **rows}.items():
        parent = uri.rpartition("/")[0]
        if parent in children:
            # A file and a folder never share an address: the set refuses it (PLUG-80).
            children[parent].setdefault(uri, row)
    return {
        uri: tuple(sorted(found.values(), key=lambda row: row["uri"]))
        for uri, found in children.items()
    }


@dataclass(frozen=True)
class _Build:
    """What one build key is served: the admitted plugins and what they serve.

    ``files`` is each prompt, agent and rule file served, by its address, and
    ``folders`` each of their folders' children (PLUG-66, PLUG-68), rewritten or not.
    ``entries`` is each skill's ``SKILL.md`` row, as ``resources/list`` shows it
    (SKL-8), made with the build. ``owners`` is the plugin that serves each skill's
    root and each prompt, agent or rule folder, by URI, made with the build: what a
    read's labels are looked up in.
    """

    admitted: tuple[Plugin, ...]
    catalogue: Mapping[str, skills.Skill]
    prompts: tuple[Prompt, ...]
    agents: tuple[Agent, ...]
    rewritten: bool  # the rewriter chain was not empty
    indexes: Mapping[str, TextResource | None]
    files: Mapping[str, _Material] = field(default_factory=lambda: MappingProxyType({}))
    folders: Mapping[str, tuple[dict, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    entries: tuple[skills.SkillFileResource, ...] = ()
    owners: Mapping[str, Plugin] = field(default_factory=lambda: MappingProxyType({}))
    # Each rule's entry (RUL-16) by its address, made from the text served.
    rules: Mapping[str, Mapping[str, Any]] = field(
        default_factory=lambda: MappingProxyType({})
    )


def _rule_entries(materials: Iterable[_Material]) -> Mapping[str, Mapping[str, Any]]:
    """The entry of each rule among ``materials``, by address, over the bytes a read of
    it returns (RUL-16)."""
    return MappingProxyType(
        {
            m.file.uri: rule_entry(m.item, m.file.uri, m.text.encode("utf-8"))
            for m in materials
            if isinstance(m.item, Rule)
        }
    )


@dataclass(frozen=True)
class _ReadLabels:
    """What telemetry labels a read of a file the layer serves with: its ``pattern``,
    and the ``library`` and ``plugin`` that serve it."""

    pattern: str
    library: str
    plugin: str


def _owners(
    admitted: Iterable[_Served],
    catalogue: Mapping[str, skills.Skill],
    materials: Iterable[_Material],
) -> Mapping[str, Plugin]:
    """The plugin that owns each skill's root, of the skills ``catalogue`` holds, and
    each prompt, agent or rule folder of ``materials``: the first plugin with a file in
    it."""
    owners: dict[str, Plugin] = {}
    for served in admitted:
        for key in served.catalogue:
            if key in catalogue:
                owners[skills._root(key)] = served.plugin
    for material in materials:
        for uri, _ in _folders_in(material)[2]:
            owners.setdefault(uri, material.served.plugin)
    return MappingProxyType(owners)


def _named(
    meta: Mapping[str, Any] | None, uri: object, owners: Mapping[str, Plugin]
) -> dict[str, Any] | None:
    """``meta`` with the plugin that serves the skill whose ``SKILL.md`` is ``uri``
    named under ``skills.META_KEY`` (PLUG-86), or ``meta`` as it is for a skill no
    plugin serves."""
    owner = owners.get(str(uri).removesuffix(f"/{skills.ENTRY}"))
    if owner is None:
        return None if meta is None else dict(meta)
    return {**(meta or {}), skills.META_KEY: {"plugin": owner.name}}


def _as_listed(children: Iterable[dict], owners: Mapping[str, Plugin]) -> list[dict]:
    """A skill folder's ``children``, the skill's ``SKILL.md`` naming its plugin as its
    ``resources/list`` row does (SKL-12)."""
    rows = []
    for child in children:
        root, _, name = child["uri"].rpartition("/")
        if name == skills.ENTRY and root in owners:
            child = {**child, "_meta": _named(child.get("_meta"), child["uri"], owners)}
        rows.append(child)
    return rows


_INDEXES = (skills.INDEX_MD, skills.INDEX_JSON)


def _pattern(scheme: str, rel: Sequence[str]) -> str:
    """The pattern a read ``rel`` below an owner has, ``rel`` its segments."""
    if rel and rel[-1] in _INDEXES:
        return f"{scheme}://{{library}}/{{path}}/{rel[-1]}"
    if scheme == "skill" and list(rel) in ([skills.ENTRY], [skills.MANIFEST]):
        return f"skill://{{library}}/{{path}}/{rel[0]}"
    return f"{scheme}://{{library}}/{{path}}"


def _labels(build: _Build, uri: str) -> _ReadLabels | None:
    """The labels of a read of ``uri``, or None when it is not the build's: a served
    prompt, agent or rule file, or anything strictly below a skill's root or a served
    folder. It reads ``build.files`` and ``build.owners`` only."""
    scheme, sep, rest = uri.partition("://")
    if not sep:
        return None
    if (material := build.files.get(uri)) is not None:
        return _labelled(_pattern(scheme, ()), material.served.plugin)
    parts = rest.split("/")
    for depth in range(len(parts) - 1, 0, -1):
        owner = build.owners.get(f"{scheme}://{'/'.join(parts[:depth])}")
        if owner is not None:
            return _labelled(_pattern(scheme, parts[depth:]), owner)
    return None


def _labelled(pattern: str, plugin: Plugin) -> _ReadLabels:
    return _ReadLabels(pattern, plugin.namespace.partition("/")[0], plugin.name)


@dataclass
class _Flight:
    """The one build being made for a key, which every reader of the key awaits."""

    done: anyio.Event
    build: _Build | None = None
    error: Exception | None = None


@dataclass
class _Memo:
    """The builds kept, least recently used first, and the ones being made."""

    builds: OrderedDict[_Key, _Build]
    flights: dict[_Key, _Flight]
