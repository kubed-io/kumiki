"""A plugin's files: finding those of each kind, reading them, and what was read."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from urllib.parse import quote

from fastmcp.prompts import Prompt

from . import include as _include
from . import skills
from .agents import Agent
from .agents import usable_name as _usable
from .base import CommandReader, log
from .manifest import Plugin, _inside, _readable
from .rules import Rule


def _inlined(
    plugin: Plugin, base: Path, path: str, text: str, skill_dir: str | None
) -> str:
    """``text``, the file at root-relative ``path``, with its `@` includes inlined
    (PLUG-87): ``skill_dir`` is its skill's folder, ``""`` for the root, None in a
    command. An include left as written is logged, once, as this runs once per read."""

    def read(var: str, rel: str) -> str:
        if var == "CLAUDE_SKILL_DIR":
            if skill_dir is None:
                raise LookupError("${CLAUDE_SKILL_DIR} names no folder in a command")
            rel = _joined(skill_dir, rel)
        target = _readable(base, rel)
        if target is None:
            raise LookupError("no such file inside the plugin")
        try:
            return _decoded(target.read_bytes())
        except (OSError, UnicodeDecodeError) as exc:
            raise LookupError(str(exc) or type(exc).__name__) from exc

    text, left = _include.inline(text, read)
    for include, reason in left:
        log.warning(
            "plugin %s: %s: %s is not inlined: %s", plugin.name, path, include, reason
        )
    return text


def _with_includes(
    plugin: Plugin, base: Path, where: str, skill: skills.Skill
) -> skills.Skill | str:
    """``skill``, its ``SKILL.md`` body's includes inlined (PLUG-87), rebuilt only
    when that changed it; the reason FastMCP refuses the rebuilt one in its place."""
    data = skill.files.get(skills.ENTRY)
    if data is None:
        return skill
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    new = _inlined(plugin, base, _joined(where, skills.ENTRY), text, where)
    if new == text:
        return skill
    try:
        return skills.Skill.from_files({**skill.files, skills.ENTRY: new})
    except ValueError as exc:
        return skills._reason(exc)


def _skill_folders(base: Path, folder: str, notes: list[str]) -> list[tuple[str, Path]]:
    """Each skill in ``folder``, as its name and its folder, as Claude Code finds them
    (PLUG-19).

    A skills folder that itself holds a ``SKILL.md`` is that skill, under its own name.
    Otherwise a skill is a folder directly in ``folder`` that holds one, in name
    order: one level only. A dot folder is not searched, a symlinked folder is not
    entered, and nothing below the first level is opened, so a folder that is no skill
    is silently not one.
    """
    start = base / folder
    if _inside(start, base) is None or not start.is_dir():
        notes.append(f"skills entry '{folder}' is not a folder in the plugin")
        return []
    if (start / skills.ENTRY).is_file():
        return [(start.name, start)]
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(start):
        here = Path(dirpath)
        if here == start:
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            continue
        if skills.ENTRY in filenames:
            found.append((here.name, here))
        dirnames[:] = []
    return sorted(found)


def _md_files(
    base: Path, kind: str, entries: Iterable[str], notes: list[str]
) -> list[tuple[Path, tuple[str, ...], tuple[str, ...]]]:
    """The ``.md`` files each entry names, each with its folders' name segments and
    its place, the segments of its address below the namespace (PLUG-66).

    A listed file is itself, with no segment, placed at its path below ``kind``'s
    folder when the entry starts with it, else at its path below the root: the entry
    decides, never the resolved path. A folder is read at any depth, in path order,
    each folder between it and the file a segment, and each file placed at its path
    below the folder; a dot folder is not read, and a file that resolves outside the
    root is not either.
    """
    found: list[tuple[Path, tuple[str, ...], tuple[str, ...]]] = []
    for entry in entries:
        path = base / entry
        if entry.endswith(".md"):
            if _readable(base, entry) is None:
                notes.append(f"{kind} entry '{entry}' is not in the plugin")
            else:
                parts = PurePosixPath(entry).parts
                found.append((path, (), parts[1:] if parts[0] == kind else parts))
            continue
        if _inside(path, base) is None or not path.is_dir():
            notes.append(f"{kind} entry '{entry}' is not a folder in the plugin")
            continue

        def unlisted(exc: OSError, entry: str = entry) -> None:
            where = Path(exc.filename or base / entry)
            if where.is_relative_to(base):
                entry = where.relative_to(base).as_posix()
            notes.append(f"{kind} entry '{entry}' cannot be listed: {exc}")

        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(path, onerror=unlisted):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            here = Path(dirpath)
            files += (
                here / name
                for name in filenames
                if name.endswith(".md")
                and not name.startswith(".")
                and _readable(base, (here / name).relative_to(base))
            )
        for file in sorted(files, key=lambda f: f.relative_to(path).parts):
            place = file.relative_to(path).parts
            found.append((file, place[:-1], place))
    return found


def _rule_files(
    base: Path, notes: list[str]
) -> list[tuple[Path, tuple[str, ...], tuple[str, ...]]]:
    """A plugin's rule files (RUL-2): the ``*.md`` at any depth in ``base/rules``, as
    ``_md_files`` walks a commands folder, each with its folders and its place."""
    return _md_files(base, "rules", ("rules",), notes)


def _namespace(namespace: str | None, server: str) -> str:
    """``namespace`` as served: the server's name for None, else its ``/`` segments.

    There is no root: a blank namespace is refused.
    """
    if namespace is None:
        namespace = server
    trimmed = namespace.strip("/")
    if not trimmed.strip():
        raise ValueError(
            f"namespace {namespace!r} is empty: skills are always under a namespace, "
            "None is the server's name"
        )
    parts = trimmed.split("/")
    if any(part in (".", "..") or not _usable(part) for part in parts):
        raise ValueError(f"namespace {namespace!r} is not a path of usable names")
    return trimmed


@dataclass(frozen=True)
class _File:
    """One command, agent or rule file, as read: kept so a build can re-parse it from
    memory.

    ``path`` is root-relative, ``uri`` the ``prompt://``, ``agent://`` or ``rule://``
    address (PLUG-66) a rewriter is shown, ``data`` the raw bytes and ``text`` them as
    ``read_text`` gives them. ``stem`` and ``folders`` are what ``parse_agent`` names
    it by, and ``place`` the address's segments below the namespace: ``uri`` is
    always ``_file_uri`` of them. ``read_name`` is a prompt's or an agent's name as
    read, which its set may serve otherwise (PLUG-88, PLUG-64), its address then
    following its served name; ``meta`` the keys its set adds to an agent's ``_meta``
    (PLUG-73).
    """

    path: str
    uri: str
    data: bytes
    text: str
    item: Prompt | Agent | Rule
    stem: str
    folders: tuple[str, ...]
    place: tuple[str, ...]
    read_name: str = ""
    meta: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


def _decoded(data: bytes) -> str:
    """``data`` as ``read_text`` gives it: UTF-8, its newlines translated."""
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _file_uri(scheme: str, namespace: str, place: Iterable[str]) -> str:
    """The address of a command, agent or rule file (PLUG-66): its ``place`` under the
    namespace, quoted as a skill's URI is with ``@`` kept too, so a renamed prompt or
    agent is ``<name>@<plugin>.md`` as a client copies it."""
    return f"{scheme}://{quote('/'.join((namespace, *place)), safe='/@')}"


def _at_index(place: Iterable[str], uri: str) -> str | None:
    """Why a file at ``place`` is not served, when its address has a folder index's
    name as a segment, its own name included (PLUG-66, SKL-11); else None."""
    if any(skills._is_index(segment) for segment in place):
        return f"its address {uri} is its folder's index"
    return None


def _joined(*parts: str) -> str:
    """Root-relative path segments joined, the root ``""`` left out."""
    return "/".join(part for part in parts if part)


@dataclass
class _Read:
    """A plugin's kinds, read and checked, before anything is served."""

    catalogue: dict[str, skills.Skill]
    skill_dirs: dict[str, str]
    prompts: list[_File]
    agents: list[_File]
    by_name: dict[str, str]
    prefix: str
    skipped: list[tuple[str, str]]
    rules: list[_File]


class _Skip:
    """Records what a plugin does not serve: its path from the root, and why."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self.skipped: list[tuple[str, str]] = []

    def relative(self, path: Path) -> str:
        return path.relative_to(self._base).as_posix()

    def __call__(self, path: Path, reason: str) -> None:
        self.skipped.append((self.relative(path), reason))


@dataclass(frozen=True)
class _Served:
    """One plugin as served: the plugin, and what it serves of each kind.

    ``skill_dirs`` maps a catalogue key to the skill's root-relative folder (``""``
    for the root). ``by_name`` and ``prefix`` are what its agents were parsed with,
    ``reader`` what its commands were read with, and what a build reads them with.
    ``plugin``, ``prompts``, ``agents`` and ``rules`` are as its set serves them
    (``_enter``); ``read`` and each ``read_`` field as read, before any set.
    """

    plugin: Plugin
    catalogue: Mapping[str, skills.Skill]
    skill_dirs: Mapping[str, str]
    prompts: tuple[_File, ...]
    agents: tuple[_File, ...]
    by_name: Mapping[str, str]
    prefix: str
    reader: CommandReader
    read: Plugin
    read_prompts: tuple[_File, ...]
    read_agents: tuple[_File, ...]
    rules: tuple[_File, ...] = ()
    read_rules: tuple[_File, ...] = ()
