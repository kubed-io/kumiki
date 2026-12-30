"""How a plugin enters a set: its prompts, agents and rules named against what the set
holds, and renamed or skipped where a name is taken."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import NamedTuple

from .agents import META_KEY, served_as
from .agents import usable_name as _usable
from .base import AgentMeta, log
from .builds import _addressed_agent, _served_prompt
from .files import _File, _file_uri, _Served
from .manifest import AgentFile, Plugin
from .prompts import _survives_json


def _owned(served: _Served) -> dict[str, str]:
    """What ``served`` serves, as the owners map names it: what -> its plugin. A
    file's address is keyed by its URI, as a skill's is (PLUG-66)."""
    name = served.plugin.name
    return {
        **dict.fromkeys(served.plugin.skills, name),
        **{f"prompt:{prompt}": name for prompt in served.plugin.prompts},
        **{file.uri: name for file in served.prompts},
        **{f"agent:{agent}": name for agent in served.plugin.agents},
        **{file.uri: name for file in served.agents},
        **{f"rule:{file.item.name}": name for file in served.rules},
        **{file.uri: name for file in served.rules},
    }


class _Named(NamedTuple):
    """A prompt or an agent file as its set names it: its ``uri`` and ``place`` follow
    ``name``, and ``clash`` is the plugin with its plain name when it is renamed."""

    file: _File
    name: str
    clash: str | None


def _decided(
    kind: str,
    said: str,
    files: Iterable[_File],
    owners: Mapping[str, str],
    read: Plugin,
    last: Plugin,
    skipped: list[tuple[str, str]],
) -> list[_Named]:
    """``files``, prompts or agents as ``kind`` says, named against a set's ``owners``
    (PLUG-88, PLUG-64), the ones it skips added to ``skipped``.

    A file keeps its read name when the set has none of it, else is served as
    ``<name>@<plugin>``, else is skipped, taken or not usable. Its address follows the
    name decided, its file's for its read name and ``<name>@<plugin>.md`` for a rename,
    and a file whose address the set or a file entered before it serves is skipped too,
    claiming no name (PLUG-66).
    """
    named: list[_Named] = []
    addresses: dict[str, str] = {}  # an entered file's URI -> its path
    for file in files:
        name = file.item.name
        clash = owners.get(f"{kind}:{name}")
        if clash is not None:
            name = f"{name}@{read.name}"
            reason = None
            if not _usable(read.name):
                reason = f"{kind} name {name!r} is not a usable name"
            elif (held := owners.get(f"{kind}:{name}")) is not None:
                reason = f"{kind} {name} is already served by plugin {held}"
            if reason is not None:
                _skip_file(read, last, skipped, said, file.path, reason)
                continue
            place = (f"{name}.md",)
            file = replace(
                file, uri=_file_uri(kind, read.namespace, place), place=place
            )
        # Its address, as its name gives it: another plugin's, or a file of this one
        # entered before it, named as a clash within one plugin is (PLUG-18, PLUG-66).
        if (holder := owners.get(file.uri)) is not None:
            reason = f"{file.uri} is already served by plugin {holder}"
            _skip_file(read, last, skipped, said, file.path, reason)
            continue
        if (first := addresses.get(file.uri)) is not None:
            reason = f"{file.uri} is already served by {first}"
            _skip_file(read, last, skipped, said, file.path, reason)
            continue
        addresses[file.uri] = file.path
        named.append(_Named(file, name, clash))
    return named


def _warn_renamed(kind: str, each: _Named, read: Plugin, last: tuple[str, ...]) -> None:
    """Warns that ``each`` is served renamed, unless ``last``, the names the plugin was
    last served with, has it so."""
    if each.clash is not None and each.name not in last:
        log.warning(
            f"{kind} %s is already served by plugin %s, so plugin %s serves it as %s",
            each.file.read_name,
            each.clash,
            read.name,
            each.name,
        )


def _enter(
    served: _Served, owners: Mapping[str, str], meta: AgentMeta | None
) -> _Served:
    """``served`` as it enters a set whose ``owners`` are given (PLUG-64, PLUG-88).

    Built from the plugin and its files as read, never as an earlier set served them,
    so each entry is decided afresh, in two passes. Names and addresses first
    (``_decided``): that gives the plugin as it enters. Then ``meta``, once per agent
    named, with that name and that plugin (PLUG-73): its keys are added to the agent's
    ``_meta``, and a raise skips the agent, so it claims no name.

    A rename's or a skip's warning is logged only when the plugin as last served did
    not have it, so re-entering does not warn again, and a rename's only once the
    file is served so; a bad result of ``meta`` is warned of on each entry. With
    nothing renamed, skipped or given keys this is the ``_Served`` read; with the
    outcome of the last entry, ``served`` itself, so a ``Plugin`` a server holds stays
    the one served.
    """
    read = served.read
    last = served.plugin
    skipped = list(read.skipped)
    asked = _decided(
        "prompt", "prompt", served.read_prompts, owners, read, last, skipped
    )
    prompts: list[_File] = []
    for each in asked:
        file = each.file
        if each.clash is not None:
            _warn_renamed("prompt", each, read, last.prompts)
            file = replace(
                file, item=_served_prompt(file.item, each.name, file.uri, file.text)
            )
        prompts.append(file)
    named = _decided(
        "agent", "agent file", served.read_agents, owners, read, last, skipped
    )

    # A rule's name, then its address: the first plugin in the set to serve either
    # keeps it, and the plugin is never refused for it (RUL-9).
    rules: list[_File] = []
    for file in served.read_rules:
        name = file.item.name
        # Either claim holds it: nested namespaces (``a``, ``a/b``) give one address two
        # names, as only a namespace's first segment goes into a name (PLUG-63).
        holder = owners.get(f"rule:{name}")
        if holder is not None:
            reason = f"rule {name} is already served by plugin {holder}"
        elif (holder := owners.get(file.uri)) is not None:
            reason = f"{file.uri} is already served by plugin {holder}"
        if holder is not None:
            _skip_file(read, last, skipped, "rule", file.path, reason)
            continue
        rules.append(file)
    rule_uris = _by_name(rules)
    prompt_names = tuple(file.item.name for file in prompts)

    entering = read
    changed = len(skipped) > len(read.skipped) or any(
        each.clash is not None for each in (*asked, *named)
    )
    if changed:
        entering = replace(
            read,
            prompts=prompt_names,
            agents=tuple(each.name for each in named),
            agent_files=tuple(_agent_file(each) for each in named),
            rules=rule_uris,
            skipped=tuple(skipped),
        )
    agents: list[_File] = []
    files: list[AgentFile] = []
    for each in named:
        file, name, clash = each
        keys: Mapping[str, object] = file.meta
        if meta is not None:
            try:
                keys = _agent_meta(meta, name, entering)
            except Exception as exc:  # noqa: BLE001 - a server's agent_meta fails one agent, never its plugin (PLUG-73)
                reason = str(exc) or type(exc).__name__
                failed = (file.path, f"agent_meta failed: {reason}")
                if failed not in last.skipped:
                    log.error(
                        "plugin %s: agent_meta failed on agent %s, so it is not "
                        "served: %s",
                        read.name,
                        name,
                        reason,
                    )
                skipped.append(failed)
                changed = True
                continue
        if keys:
            changed = True
        _warn_renamed("agent", each, read, last.agents)
        if clash is not None or keys:
            # A renamed file's uri and place were set with its name, above.
            agent = _addressed_agent(served_as(file.item, name, keys), file.uri)
            file = replace(file, item=agent, meta=keys)
        agents.append(file)
        files.append(_agent_file(each))

    if not changed:
        if last is read:
            return served
        return replace(
            served,
            plugin=read,
            prompts=served.read_prompts,
            agents=served.read_agents,
            rules=served.read_rules,
        )
    plugin = replace(
        read,
        prompts=prompt_names,
        agents=tuple(file.item.name for file in agents),
        agent_files=tuple(files),
        rules=rule_uris,
        skipped=tuple(skipped),
    )
    entered = replace(
        served, prompts=tuple(prompts), agents=tuple(agents), rules=tuple(rules)
    )
    if plugin == last:
        if (entered.prompts, entered.agents, entered.rules) == (
            served.prompts,
            served.agents,
            served.rules,
        ):
            return served
        # Only the agents' keys differ: the Plugin a server holds stays the one served.
        plugin = last
    return replace(entered, plugin=plugin)


def _agent_file(each: _Named) -> AgentFile:
    return AgentFile(each.name, each.file.path, renamed=each.clash is not None)


def _by_name(rules: Iterable[_File]) -> tuple[str, ...]:
    """The ``rule://`` URIs of ``rules``, in name order (RUL-12)."""
    return tuple(file.uri for file in sorted(rules, key=lambda f: f.item.name))


def _skip_file(
    read: Plugin,
    last: Plugin,
    skipped: list[tuple[str, str]],
    said: str,
    path: str,
    reason: str,
) -> None:
    """Adds the file at ``path``, a ``said``, to ``skipped``, warned of when the plugin
    as last served did not skip it so."""
    if (path, reason) not in last.skipped:
        # ``said`` is in the template, not an argument: a server's log filter tells
        # the kinds apart by the record's template.
        log.warning(f"plugin %s: {said} %s is skipped: %s", read.name, path, reason)
    skipped.append((path, reason))


def _agent_meta(fn: AgentMeta, name: str, plugin: Plugin) -> Mapping[str, object]:
    """The keys ``fn`` adds to agent ``name``'s ``_meta``, as their JSON round trip,
    so the server cannot change them later; empty for None (PLUG-73).

    The layer's own key is dropped, and a result that is not a dict, or does not
    survive JSON, is dropped whole, each with a warning. A raise is the caller's.
    """
    result = fn(name, plugin)
    if result is None:
        return MappingProxyType({})
    about = f"plugin {plugin.name}: agent_meta for agent {name}"
    if not isinstance(result, Mapping):
        log.warning(
            "%s returned %s, not a dict; it is dropped", about, type(result).__name__
        )
        return MappingProxyType({})
    keys = dict(result)
    if META_KEY in keys:
        log.warning(
            "%s returned %s, which is the layer's; it is dropped", about, META_KEY
        )
        del keys[META_KEY]
    if not _survives_json(keys):
        log.warning("%s is not representable as JSON; it is dropped", about)
        return MappingProxyType({})
    return MappingProxyType(json.loads(json.dumps(keys, allow_nan=False)))
