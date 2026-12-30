"""One build's rewriting: the server's rewriters run over each plugin's text, and the
gateway's prefix written into what a command renders."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any

from fastmcp.prompts import Message, Prompt, PromptResult
from fastmcp.resources import TextResource
from mcp_types import TextContent

from ..delivery import gateway
from . import skills
from .agents import Agent, parse_agent, served_as
from .base import _read_command, log
from .builds import (
    _addressed_agent,
    _as_listed,
    _folders_in,
    _linked,
    _Material,
    _read_place,
    _served_prompt,
)
from .files import _File, _joined, _Served
from .manifest import Plugin
from .media import text_of
from .rewrite import Kind, RewriteFailed, Rewriter, Site, name_of, run
from .rules import Rule, parse_rule


class _Prefixed(Prompt):
    """A command that writes the prefix into what it renders (GW-7): its text is
    rewritten with the build, but an argument is given at the request, so the
    rendered text is written again. An address already prefixed is left alone.

    It wraps any ``Prompt`` a reader gives (PLUG-62), served as ``inner`` is, its own
    ``_render`` and ``convert_result`` included, and prefixes the text of each text
    message in the result. Other content passes as it is.
    """

    inner: Prompt
    prefix: str
    schemes: tuple[str, ...] = gateway.SCHEMES

    async def _render(self, arguments: dict[str, Any] | None = None) -> PromptResult:
        # FastMCP serves a prompt by its _render, so the inner prompt's own _render and
        # convert_result decide what is served, and only its texts are written here.
        result = await self.inner._render(arguments)
        if not result.messages:  # an InputRequiredPromptResult, say: nothing to write
            return result
        return result.model_copy(
            update={"messages": [self._message(m) for m in result.messages]}
        )

    def _message(self, message: Message) -> Message:
        content = message.content
        if not isinstance(content, TextContent):
            return message
        text = gateway._write(content.text, self.prefix, self.schemes)
        return message.model_copy(
            update={"content": content.model_copy(update={"text": text})}
        )


class _Rewrite:
    """One build's rewriting: ``chain`` run over what each admitted plugin serves.

    Each method gives what is served in place of one item, or None when the item
    fails (PLUG-59): it is logged at error and left out of the build.
    """

    def __init__(
        self, chain: tuple[Rewriter, ...], view: Hashable, admitted: tuple[Plugin, ...]
    ) -> None:
        self._chain = chain
        self._view = view
        self._admitted = admitted
        self._skills: dict[int, Mapping[str, str]] = {}  # one per plugin per build

    def _site(self, served: _Served, kind: Kind, path: str, uri: str) -> Site:
        folders = self._skills.get(id(served))
        if folders is None:
            folders = self._skills[id(served)] = MappingProxyType(
                {served.skill_dirs[k]: skills._root(k) for k in served.catalogue}
            )
        return Site(
            plugin=served.plugin,
            namespace=served.plugin.namespace,
            kind=kind,
            path=path,
            uri=uri,
            view=self._view,
            admitted=self._admitted,
            skills=folders,
        )

    def _failed(
        self, served: _Served, by: str | None, path: str, what: str, reason: str
    ) -> None:
        """Logs an item left out. ``by`` is the rewriter that failed it, None for a
        re-parse or a rename, which every rewriter in the chain may have caused."""
        log.error(
            "plugin %s: %s failed on %s, so %s is not served for view %r: %s",
            served.plugin.name,
            by or ", ".join(name_of(rewriter) for rewriter in self._chain),
            path,
            what,
            self._view,
            reason,
        )

    def _run(self, served: _Served, site: Site, text: str, what: str) -> str | None:
        try:
            return run(self._chain, site, text)
        except RewriteFailed as exc:
            self._failed(served, exc.rewriter, site.path, what, exc.reason)
            return None

    def skill(
        self, served: _Served, key: str, skill: skills.Skill
    ) -> skills.Skill | None:
        """The skill at ``key``, its text files rewritten: the one read when none
        changes, else rebuilt, failed when FastMCP refuses it or its name changes."""
        folder = served.skill_dirs[key]
        what = skills._file_uri(key, skills.ENTRY)
        files: dict[str, str | bytes] = dict(skill.files)
        changed = False
        for file, data in skill.files.items():
            text = text_of(file, data)
            if text is None:
                continue  # served as it is (PLUG-58)
            path = _joined(folder, file)
            site = self._site(served, "skill", path, skills._file_uri(key, file))
            new = self._run(served, site, text, what)
            if new is None:
                return None
            if new != text:
                files[file] = new
                changed = True
        if not changed:
            return skill
        entry = _joined(folder, skills.ENTRY)
        try:
            built = skills.Skill.from_files(files)
        except ValueError as exc:
            self._failed(served, None, entry, what, skills._reason(exc))
            return None
        if built.name != skill.name:
            reason = f"its name is now {built.name!r}, not {skill.name!r}"
            self._failed(served, None, entry, what, reason)
            return None
        return built

    def prompt(self, served: _Served, file: _File) -> tuple[Prompt, str | None] | None:
        """A command, rewritten, and its text when that changed (else None): the one
        served when its text is unchanged, else read again, under the name it was read
        with, by the reader it was read with (PLUG-62), and served under the name its
        set gave it (PLUG-88)."""
        item = file.item
        what = f"prompt {item.name}"
        site = self._site(served, "command", file.path, file.uri)
        new = self._run(served, site, file.text, what)
        if new is None:
            return None
        if new == file.text:
            return item, None
        prompt = _read_command(
            served.reader, new, file.path, file.read_name, served.plugin
        )
        if isinstance(prompt, str):
            self._failed(served, None, file.path, what, prompt)
            return None
        return _served_prompt(prompt, item.name, file.uri, new), new

    def agent(self, served: _Served, file: _File) -> tuple[Agent, str | None] | None:
        """An agent, rewritten, and its text when that changed (else None): the one
        served when its text is unchanged, else re-parsed and served under the name
        its set gave it (PLUG-64), failed when it no longer parses or is named
        otherwise than it was read."""
        item = file.item
        what = f"agent {item.name}"
        site = self._site(served, "agent", file.path, file.uri)
        new = self._run(served, site, file.text, what)
        if new is None:
            return None
        if new == file.text:
            return _linked(served, file, item, self._admitted), None
        agent = parse_agent(
            new, served.by_name, served.prefix, stem=file.stem, folders=file.folders
        )
        if isinstance(agent, str):
            self._failed(served, None, file.path, what, agent)
            return None
        if agent.name != file.read_name:
            reason = f"its name is now {agent.name!r}, not {file.read_name!r}"
            self._failed(served, None, file.path, what, reason)
            return None
        addressed = _addressed_agent(served_as(agent, item.name, file.meta), file.uri)
        return _linked(served, file, addressed, self._admitted), new

    def rule(self, served: _Served, file: _File) -> tuple[Rule, str | None] | None:
        """A rule, rewritten, and its text when that changed (else None): the one read
        when its text is unchanged, else re-parsed under its name, and failed when it no
        longer reads as a rule or its trigger is another (RUL-13)."""
        item = file.item
        what = f"rule {item.name}"
        site = self._site(served, "rule", file.path, file.uri)
        new = self._run(served, site, file.text, what)
        if new is None:
            return None
        if new == file.text:
            return item, None
        rule = parse_rule(new, item.name)
        if isinstance(rule, str):
            self._failed(served, None, file.path, what, rule)
            return None
        if rule.trigger != item.trigger:
            reason = f"its trigger is now {rule.trigger!r}, not {item.trigger!r}"
            self._failed(served, None, file.path, what, reason)
            return None
        return rule, new

    def file_indexes(
        self,
        folders: Mapping[str, tuple[dict, ...]],
        files: Mapping[str, _Material],
    ) -> dict[str, TextResource | None]:
        """Each prompt, agent and rule folder's ``_index.md`` and ``_index.json``,
        rendered from ``folders`` and rewritten; None for one that failed (PLUG-68).

        Its site is the first plugin of ``files`` with a file in the folder, at the
        folder's path in it: the file's folder, less one segment for each folder
        between the index's and the file where it was read. A renamed file's address
        is its name's, at the namespace's top (PLUG-66), but its file stays where it
        was read, so the segments are counted from its place as read.
        """
        first: dict[str, tuple[_Material, int]] = {}
        for material in files.values():
            for uri, depth in _folders_in(material)[2]:
                first.setdefault(uri, (material, depth))
        found: dict[str, TextResource | None] = {}
        for folder, children in folders.items():
            material, depth = first[folder]
            parts = PurePosixPath(material.file.path).parent.parts
            # The place as read ends in a suffix of the file's folder, and depth is
            # below its length, so this drops what is there and never more. A leading
            # part's site is its plugin's namespace folder (PLUG-80).
            below = len(_read_place(material)) - 1 - max(depth, 0)
            path = _joined(*parts[: len(parts) - below])
            for name in (skills.INDEX_MD, skills.INDEX_JSON):
                uri = f"{folder}/{name}"
                resource = skills._index_of(uri, list(children))
                site = self._site(material.served, "index", path, uri)
                new = self._run(material.served, site, resource.text, uri)
                found[uri] = (
                    None if new is None else resource.model_copy(update={"text": new})
                )
        return found

    async def indexes(
        self,
        served: _Served,
        key: str,
        skill: skills.Skill,
        provider: skills.SkillManifestProvider,
        owners: Mapping[str, Plugin],
    ) -> dict[str, TextResource | None]:
        """Each folder's ``_index.md`` and ``_index.json`` of ``skill``, at ``key``,
        both rendered from its folders' children, listed in one pass with ``provider``,
        and rewritten; None for one that failed. ``owners`` is the build's. The skill
        was trimmed of its reserved files when it was read, so it is not trimmed (or
        warned of) again."""
        found: dict[str, TextResource | None] = {}
        folders = await skills._skill_children(provider, key, skill)
        for rel in sorted(folders):
            children = _as_listed(folders[rel], owners)
            path = _joined(served.skill_dirs[key], rel)
            folder = skills._folder_uri(key, rel)
            for name in (skills.INDEX_MD, skills.INDEX_JSON):
                uri = f"{folder}/{name}"
                resource = skills._index_of(uri, children)
                site = self._site(served, "index", path, uri)
                new = self._run(served, site, resource.text, uri)
                found[uri] = (
                    None if new is None else resource.model_copy(update={"text": new})
                )
        return found
