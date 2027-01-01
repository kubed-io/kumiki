"""Plugins: what a server registers, read the Claude way and served by one rule set.

A server says which plugin to serve, ``mcp.add_plugin(address)``, and this layer does
the rest. A ``PluginLoader`` turns the address into a local folder, and that is all a
loader does: ``LocalLoader`` serves a folder in place, and a loader for any other
scheme is registered with ``mcp.add_loader``. The folder is read here, never by a
loader, as a Claude plugin: ``.claude-plugin/plugin.json`` for its metadata and the
component paths it declares beside or instead of the conventional ``skills/``,
``commands/`` and ``agents/``. What the manifest says is fetched content, never
trusted as a path: a component path that leaves the plugin root is dropped with a
warning naming it.

Each kind is then served by its rules: skills by ``kubed.mcp.skills``, commands as MCP
prompts (``kubed.mcp.prompts``) and agents through the agents extension
(``kubed.mcp.agents``). A server has one provider of each kind, whatever its plugins,
and each reads what its request is pinned to: the plugins served once the request's
view has run, of those its view admits (``mcp.plugin_view``), built once per build key
and reused.
A build runs the server's rewriters (``mcp.add_rewriter``) over the text it serves, from
what was read and never from the disk.
The layout and names are Claude Code's: a skill is one folder below ``skills/`` or a
declared skills folder, or a skills folder that itself holds a ``SKILL.md``, while
commands and agents are files at any depth, each folder adding a name segment, Claude
Code's ``:`` written ``_`` (``commands/db/migrate.md`` is ``db_migrate``). A plugin
added with no namespace is the server's own, its skills under ``skill://<server
name>/``; there is no root, and an empty namespace is refused. Plugins added under one
namespace merge, and a second thing at one address is refused.
"""

from __future__ import annotations

import inspect
import os
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import quote

import anyio
import anyio.lowlevel
from fastmcp import FastMCP
from fastmcp.prompts import Prompt
from fastmcp.resources import TextResource
from opentelemetry import trace

from kubed.core import Group

from ..delivery import gateway
from ..delivery.delivery import BinaryPointer, Resolved, SkillCount, _resolved
from ..delivery.request import _warn_once
from ..protocol import AdvertiseLegacyExtensions
from ..resources.tools import TOOL_NAMES, Words, _ResourceTools, _Words
from . import skills
from .agents import EXTENSION_ID, SETTINGS, Agent, parse_agent
from .agents import usable_name as _usable
from .base import AgentMeta, CommandReader, PluginError, _read_command, log
from .build_rewrite import _Prefixed, _Rewrite
from .builds import (
    _addressed_agent,
    _addressed_prompt,
    _as_served,
    _Build,
    _Flight,
    _folder_rows,
    _Key,
    _labels,
    _linked,
    _Material,
    _material,
    _Memo,
    _named,
    _owners,
    _ReadLabels,
    _rule_entries,
)
from .files import (
    _at_index,
    _decoded,
    _File,
    _file_uri,
    _inlined,
    _md_files,
    _namespace,
    _Read,
    _rule_files,
    _Served,
    _skill_folders,
    _Skip,
    _with_includes,
)
from .loaders import _SCHEME, LocalLoader, PluginLoader
from .manifest import AgentFile, Plugin, read_plugin
from .naming import _by_name
from .pin import _EVERY, _PINS, View, _Pin, _State
from .prompts import read_command
from .providers import _Agents, _count, _Files, _Prompts, _Rules, _Skills
from .reserved import (
    _RESERVED_TEXT,
    _own_reserved,
    _own_tool,
    _reserved,
    _serves_itself,
)
from .rewrite import Rewriter, Site
from .rules import EXTENSION_ID as RULES_ID
from .rules import parse_rule
from .sets import PluginSet

# A proxy until a tracer provider is set: what a build's span is made with (TEL-24).
_TRACER = trace.get_tracer("kubed.mcp")

LOADERS = Group("loaders.mcp.kubed.io", scheme_attr="schemes")
# No ``base``: PluginLoader is a Protocol with a data member, which issubclass refuses.

# How many builds are kept, the least recently used dropped first (PLUG-55), a
# prefixed one before any with none (GW-6).
BUILDS = 64


class Plugins:
    """A server's plugins and loaders: what ``QuickMCP`` delegates to.

    Everything a plugin serves is read and checked against the set it joins before any
    of it is served, so a refused plugin leaves no trace. What is served is a
    ``_State``, replaced whole by ``serve`` and never changed in place. The server's
    one skills provider, prompts provider and agents extension read the request's pin
    instead (``pinned``): a build of what the view admits of the state served once the
    request's view has run.
    """

    def __init__(
        self, server: FastMCP, container: Any = None, *, installed: bool = True
    ) -> None:
        """``installed`` is whether a loader may come from the group ``LOADERS``."""
        self._server = server
        self._container = container
        self._installed = installed
        # Called after each set that is served, from the thread that served it.
        self.on_serve: Callable[[], None] | None = None
        self._loaders: dict[str, PluginLoader] = {}
        # Schemes whose loader a server may replace once: the built-in file (PLUG-61).
        self._replaceable: set[str] = {"file"}
        self._skills: _Skills | None = None
        self._prompts: _Prompts | None = None
        self._files: _Files | None = None
        self._agents: _Agents | None = None
        self._rules: _Rules | None = None
        self._tools: _ResourceTools | None = None
        self._pointer: BinaryPointer | None = None
        self._words = _Words()
        self._instructions: Callable[[Resolved], str | None] = lambda resolved: None
        self._state = _State(0, ())
        self._view: Callable[[], View | Awaitable[View]] | None = None
        self._rewriters: tuple[Rewriter, ...] = ()
        self._reader: CommandReader = read_command
        self._agent_meta: AgentMeta | None = None
        self._memo = _Memo(OrderedDict(), {})
        # Builds are made one at a time, in the order asked for (PLUG-55, #99).
        self._building = anyio.Lock()
        # The gateway targets already warned of as a plugin namespace (GW-16).
        self._shadowed: set[str] = set()
        self.add_loader(LocalLoader())
        self._replaceable = {"file"}

    @property
    def current(self) -> tuple[_Served, ...]:
        return self._state.current

    @property
    def generation(self) -> int:
        return self._state.generation

    @property
    def served(self) -> tuple[Plugin, ...]:
        return tuple(served.plugin for served in self.current)

    def add_loader(self, loader: PluginLoader) -> None:
        schemes = tuple(scheme.lower() for scheme in loader.schemes)
        if not schemes:
            raise ValueError(f"{type(loader).__name__} names no scheme")
        for scheme in schemes:
            if scheme in self._loaders and scheme not in self._replaceable:
                raise ValueError(f"a loader for {scheme}:// is already registered")
        for scheme in schemes:
            self._loaders[scheme] = loader
            self._replaceable.discard(scheme)

    def _loader_for(self, address: str) -> PluginLoader:
        match = _SCHEME.match(address)
        scheme = match.group(1).lower() if match else "file"
        loader = self._loaders.get(scheme)
        if loader is not None:
            return loader
        if not self._installed:
            names = ", ".join(sorted(self._loaders))
            raise PluginError(
                f"no loader for {scheme}:// addresses, and there is one for {names}: "
                "add_loader() takes more"
            )
        try:
            installed = LOADERS.for_url(f"{scheme}://")
        except LookupError as error:
            names = ", ".join(LOADERS.schemes) or "none"
            raise PluginError(
                f"no loader for {scheme}:// addresses: register one with "
                "mcp.add_loader() or install a distribution that registers one in "
                f"{LOADERS.name} (installed: {names})"
            ) from error
        loader = self._built(installed)
        if LOADERS.lifetime == "singleton":
            for listed in (scheme, *loader.schemes):
                self._loaders.setdefault(listed.lower(), loader)
        return loader

    def _built(self, cls: Any) -> PluginLoader:
        """A loader of the installed class, built as the container builds: by
        annotation, with the group's lifetime."""
        who = f"{LOADERS.name}: {getattr(cls, '__qualname__', repr(cls))!r}"
        by = LOADERS.registered_by(cls)
        try:
            if self._container is not None:
                loader = self._container.build_now(cls)
            else:
                loader = cls()
            _ = (loader.schemes, loader.materialise)  # a loader has both
        except Exception as exc:
            raise PluginError(
                f"{who} can't be built ({by}): {type(exc).__name__}: {exc}"
            ) from exc
        return loader

    def plugin_set(self) -> PluginSet:
        return PluginSet(self)

    def serve(self, staging: PluginSet) -> None:
        """Makes ``staging`` the served set, in one assignment (PLUG-51)."""
        if staging._plugins is not self:
            raise ValueError("this plugin set belongs to another server")
        served = tuple(staging._served)
        if served:
            try:
                self._check_first()
            except PluginError as exc:
                raise PluginError(f"the plugin set is not served: {exc}") from None
        self._providers(served)
        self._state = _State(self._state.generation + 1, served)
        self._memo = _Memo(OrderedDict(), {})  # last: no build of the old set is kept
        if self.on_serve is not None:
            self.on_serve()

    def prepare(self) -> None:
        """Brings all that any set can need, before there is one. FastMCP takes no
        extension once it serves, so without this a set that comes then can't have the
        first skill, nor the first plugin."""
        self._check_first()
        self._providers((), prepare=True)

    def check_own(self, uri: object) -> None:
        """Refuses ``uri`` for the server's own resource once it has a plugin, when it
        is under a reserved scheme (PLUG-72)."""
        if self._files is not None and _reserved(uri):
            raise ValueError(
                f"{uri}: {_RESERVED_TEXT} are reserved for the plugins in a server "
                "that has one"
            )

    def serve_tools(self) -> None:
        """Serves ``list_resources`` and ``read_resource``, and writes the prefix into
        what every tool sends, once: the first plugin brings them, and so does the
        first library (DLV-6, GW-10). The caller has refused the server's own tool of
        either name (``_check_first``, ``Libraries.add``)."""
        if self._tools is not None:
            return
        self._tools = _ResourceTools(
            lambda: self._pointer,
            lambda: self._words,
            lambda resolved: self._instructions(resolved),
        )
        self._server.add_provider(self._tools)
        self._server.add_middleware(gateway._WriteThePrefix(self._server))

    def check_own_tool(self, name: str | None) -> None:
        """Refuses ``name`` for the server's own tool once it has a plugin or a library,
        when the plugin layer serves a tool by that name itself (DLV-7)."""
        if self._tools is not None and name in TOOL_NAMES:
            raise ValueError(
                f"{name}: {_serves_itself(name)}, so the server's own is refused "
                "(DLV-7)"
            )

    def _check_first(self) -> None:
        """Refuses the server's first plugin when the server has its own resource
        under a reserved scheme (PLUG-72), or its own tool by a name the plugin layer
        serves (DLV-7). Once it has a plugin, ``check_own`` and ``check_own_tool``
        keep it from getting one."""
        if self._files is not None:
            return
        uri = _own_reserved(self._server)
        if uri is not None:
            raise PluginError(
                f"the server has its own resource at {uri}, and {_RESERVED_TEXT} are "
                "the plugins'"
            )
        name = _own_tool(self._server)
        if name is not None:
            raise PluginError(
                f"the server has its own tool {name}, but {_serves_itself(name)}: "
                f"remove the server's {name} (DLV-7)"
            )

    def set_binary_pointer(self, fn: BinaryPointer) -> None:
        """Makes ``fn`` what ``read_resource`` asks where a binary's link is listed
        (DLV-6), in place of any earlier one."""
        self._pointer = fn

    def describe_tools(
        self, *, list_resources: Words = None, read_resource: Words = None
    ) -> None:
        """Sets what the two resource tools say they are for (DLV-25): a text, or a
        function of the request's ``Resolved`` that gives one or None."""
        self.set_tool_words(_Words(list_resources, read_resource))

    def set_tool_words(self, words: _Words) -> None:
        """Makes ``words`` what the resource tools say they are for (DLV-25), in place
        of any earlier ones."""
        self._words = words

    def set_instructions(self, fn: Callable[[Resolved], str | None]) -> None:
        """Makes ``fn`` what ``read_resource`` asks for the server's instructions for a
        client that shows its model none (DLV-26), in place of any earlier one."""
        self._instructions = fn

    def set_view(self, fn: Callable[[], View | Awaitable[View]]) -> None:
        """Makes ``fn`` the view, called once per request and awaited when it returns
        an awaitable (PLUG-53)."""
        self._view = fn
        self._memo = _Memo(OrderedDict(), {})  # last: no build of the old view is kept

    def add_rewriter(self, fn: Rewriter) -> None:
        """Adds ``fn`` to the end of the rewriters, run by every build (PLUG-56)."""
        self._rewriters = (*self._rewriters, fn)
        self._memo = _Memo(OrderedDict(), {})  # last: no build without it is kept

    def set_command_reader(self, fn: CommandReader) -> None:
        """Makes ``fn`` the reader of every plugin read from now on (PLUG-62). A
        plugin read already keeps the reader it was read with, so no build changes."""
        self._reader = fn

    def set_agent_meta(self, fn: AgentMeta) -> None:
        """Makes ``fn`` the ``agent_meta`` of every plugin entering a set from now on
        (PLUG-73), in place of any earlier one. It runs on set entry, never in a
        build, so the plugins served keep their keys, and no build changes, until
        they next enter a set."""
        self._agent_meta = fn

    def _chain(self, key: _Key) -> tuple[Rewriter, ...]:
        """The rewriters a build for ``key`` runs, in order: the one place the order
        is decided. Empty means no rewriting, and no copies.

        A prefix (GW-5) is written by one last rewriter, after the server's own, so
        none of them sees the prefix and none can undo it.
        """
        prefix = self._prefix_of(key)
        if prefix is None:
            return self._rewriters
        schemes = self._schemes_in(key)

        def write(site: Site, text: str) -> str:
            return gateway._write(text, prefix, schemes)

        write.__name__ = write.__qualname__ = "gateway prefix (GW-5)"  # PLUG-59's log
        return (*self._rewriters, write)

    def _key(self, state: _State, view: View, prefix: str | None) -> _Key:
        """The build key of ``view`` over ``state`` and the request's ``prefix``: the
        one place a key is made. No prefix is None, so a server behind no gateway
        keeps the one build it always had (GW-6). A prefixed key of a server with
        libraries holds the schemes it serves as a fourth part, so a library added
        later is written into the next build; with none the key is as it always was,
        and a plain build is never touched."""
        schemes = gateway._schemes_of(self._server)
        if prefix is None or schemes == gateway.SCHEMES:
            return (state.generation, view.key, prefix)
        return (state.generation, view.key, prefix, schemes)

    @staticmethod
    def _schemes_in(key: _Key) -> tuple[str, ...]:
        """The schemes part of a key ``_key`` made; a key of three parts, a prefixed
        one built by hand, has the plugins' alone."""
        if len(key) < 4:
            return gateway.SCHEMES
        schemes = key[3]
        assert isinstance(schemes, tuple)
        return schemes

    @staticmethod
    def _prefix_of(key: _Key) -> str | None:
        """The prefix part of a key ``_key`` made: the one place it is read back."""
        prefix = key[2]
        assert prefix is None or isinstance(prefix, str)
        return prefix

    async def pinned(self) -> _Pin:
        """The request's pin, made by its first reader; off a request, a fresh one.

        A failure to pin is stored in the request's slot and raised to every reader,
        and ``_PinScope`` fails the request with it.
        """
        slot = (_PINS.get() or {}).get(self)
        if slot is None:
            return await self._pin()
        while slot.pin is None and slot.error is None:
            if slot.done is None:
                done = slot.done = anyio.Event()
                try:
                    slot.pin = await self._pin()
                except Exception as exc:  # noqa: BLE001 - any failure to pin must fail the request (PLUG-53), not be swallowed by FastMCP
                    slot.error = exc
                finally:
                    if slot.pin is None and slot.error is None:
                        slot.done = None  # cancelled: the next reader pins afresh
                    done.set()
            else:
                await slot.done.wait()
        if slot.error is not None:
            raise slot.error
        return slot.pin

    def _read_labels(self, uri: str) -> _ReadLabels | None:
        """The labels of a read of ``uri``, from the build the request already pinned.

        It never pins: a read that pinned no build (none served, one answered without a
        provider, one that failed to pin) is not the layer's, and gives None.
        """
        slot = (_PINS.get() or {}).get(self)
        pin = None if slot is None else slot.pin
        return None if pin is None or not self.current else _labels(pin.build, uri)

    async def _pin(self) -> _Pin:
        """One pin, made fresh. The view runs first, so a set it serves (PLUG-51) is
        what the request reads. The memo and the state are taken after it and before
        any await, and a build is stored only while its memo is still the server's, so
        a change made during a build is never stored where a later request finds it. A
        view may serve; nothing else. An async view's set is read after it returns,
        like a sync one's."""
        view = await self._call_view()
        return await self._pin_view(view)

    async def _call_view(self) -> View:
        """The one place a view is called. An awaitable result is awaited in the
        caller's task, never in a thread, and a view replaced during that await is
        called in its place."""
        while True:
            fn = self._view
            if fn is None:
                return _EVERY
            view = fn()
            if not inspect.isawaitable(view):
                return view  # a sync view: today's path exactly
            view = await view
            if self._view is fn:
                return view
            # plugin_view landed while it awaited: the new view answers (new memo)

    async def _pin_view(self, view: View) -> _Pin:
        """The pin for ``view``: the memo and the state are taken, then the key, then
        the build."""
        memo = self._memo
        state = self._state
        key = self._key(state, view, gateway.prefix())
        build = await self._build_for(memo, state, view, key)
        return _Pin(state, view, key, build)

    async def _quiet_pin(self) -> _Pin | None:
        """The request's pin for a reader that must not fail it, or None.

        The slot's pin when it holds one, and None when it holds an error, which fails
        the request anyway. Otherwise a pin made outside the slot, through the same
        build cache the request's readers share, so the first reader later finds the
        build kept; its failure is never stored there, only logged once per view and
        error (the handshake has no session, so that is across the server).
        """
        slot = (_PINS.get() or {}).get(self)
        if slot is not None and slot.pin is not None:
            return slot.pin
        if slot is not None and slot.error is not None:
            return None
        key = None
        try:
            view = await self._call_view()
            key = view.key
            return await self._pin_view(view)
        except Exception as exc:  # noqa: BLE001 - a count must never fail the handshake
            detail = f"{type(exc).__name__}: {exc}"
            if _warn_once(f"skill count {key!r}", detail):
                log.error(
                    "skill count skipped for view %r: %s: %s; "
                    "the instructions get no count",
                    key,
                    type(exc).__name__,
                    exc,
                )
            return None

    async def skill_count(self) -> SkillCount | None:
        """How many skills the mode's listing holds and how many the cap cuts, for the
        request's handshake, or None when it cannot be told (DLV-11, DLV-17). It reads
        the cached build and the request's manifests, and runs no listing. Under
        ``local``, and under ``mcp`` without ``skills`` in ``X-MCP-Listed``, it counts
        no plugin skill, so it pins no build."""
        own = await skills._own_count(self._server, self._skills)
        resolved = _resolved()
        via, listed = resolved.via, resolved.listed
        if self._skills is None:
            return _count(own, 0, resolved.max, via, listed) if own else None
        if via == "local" or (via == "mcp" and "skills" not in listed):
            return _count(own, 0, resolved.max, via, listed)
        pin = await self._quiet_pin()
        if pin is None:
            return None
        return _count(own, len(pin.build.entries), resolved.max, via, listed)

    async def _build_for(
        self, memo: _Memo, state: _State, view: View, key: _Key
    ) -> _Build:
        """The build for ``key``: kept, in flight, or made now and kept while ``memo``
        is still the server's."""
        if key in memo.builds:
            memo.builds.move_to_end(key)
            return memo.builds[key]
        flight = memo.flights.get(key)
        if flight is not None:
            with self._span(state, key, "waited"):
                await flight.done.wait()
            if flight.error is not None:
                raise flight.error
            if flight.build is None:  # its maker was cancelled: make it again
                return await self._build_for(memo, state, view, key)
            return flight.build
        flight = memo.flights[key] = _Flight(anyio.Event())
        try:
            # The span covers the wait for the lock: a trace shows each request's wait.
            with self._span(state, key, "made") as span:
                try:
                    # Only a rewritten build yields, so only it takes the lock; one
                    # that does not is never queued behind it. Taken once the flight
                    # is registered, so a second reader of the key waits on the
                    # flight, not here. The lock is not reentrant: _make never pins.
                    async with self._building if self._chain(key) else nullcontext():
                        build = flight.build = await self._make(state, view, key)
                except Exception:
                    raise
                except BaseException:
                    span.set_attribute("kubed.build.outcome", "cancelled")
                    raise
                span.set_attributes(
                    {
                        "kubed.build.skills": len(build.catalogue),
                        "kubed.build.prompts": len(build.prompts),
                        "kubed.build.agents": len(build.agents),
                    }
                )
        except Exception as exc:
            flight.error = exc  # every reader awaiting the flight raises it too
            raise
        finally:
            del memo.flights[key]
            flight.done.set()
        if memo is self._memo:
            memo.builds[key] = flight.build
            while len(memo.builds) > BUILDS:
                # A prefixed build goes first, so a client naming prefixes never
                # pushes out a build with none (GW-6).
                drop = next(
                    (k for k in memo.builds if self._prefix_of(k) is not None), None
                )
                if drop is None:
                    memo.builds.popitem(last=False)
                else:
                    del memo.builds[drop]
        return flight.build

    def _span(
        self, state: _State, key: _Key, outcome: str
    ) -> AbstractContextManager[trace.Span]:
        """The span of a build made or waited on for ``key`` (TEL-24); a kept build has
        none, as it is every request's."""
        return _TRACER.start_as_current_span(
            "kubed.mcp.build",
            attributes={
                "kubed.build.generation": state.generation,
                "kubed.build.prefixed": self._prefix_of(key) is not None,
                "kubed.build.outcome": outcome,
            },
        )

    def _warn_if_shadowed(self, prefix: str, state: _State) -> None:
        """Warn, once per target for the server's life, when ``prefix``'s target is the
        first segment of a plugin namespace in ``state``, any view's (GW-16): its
        ``skill://<target>/`` addresses read as the target's (GW-13), never the
        namespace's. Synchronous, so the check and the add are one step on the loop."""
        target = prefix[:-1]
        if target in self._shadowed or not any(
            s.plugin.namespace.partition("/")[0] == target for s in state.current
        ):
            return
        self._shadowed.add(target)
        log.warning(
            "gateway target '%s' is also a plugin namespace: its skill://%s/ "
            "addresses cannot be told from the gateway's form, so serve this server "
            "under another target",
            target,
            target,
        )

    async def _make(self, state: _State, view: View, key: _Key) -> _Build:
        """A build of what ``view`` admits of ``state``, from what was read: it never
        reads the disk. With no rewriter it serves the objects read; with any, the
        rewritten text, and each folder's indexes, rendered now. Either way it holds
        each prompt, agent and rule file and their folders (PLUG-66, PLUG-68), and
        each agent's skills are resolved among the plugins it admits (PLUG-33)."""
        chain = self._chain(key)
        prefix = self._prefix_of(key)
        if prefix is not None:
            self._warn_if_shadowed(prefix, state)
        admitted = tuple(s for s in state.current if view.admits(s.plugin))
        plugins = tuple(s.plugin for s in admitted)
        if not chain:
            read = [
                _material(s, f, _linked(s, f, f.item, plugins), _as_served(f, None))
                for s in admitted
                for f in (*s.prompts, *s.agents, *s.rules)
            ]
            plain = MappingProxyType(
                {k: skill for s in admitted for k, skill in s.catalogue.items()}
            )
            owners = _owners(admitted, plain, read)
            return _Build(
                admitted=plugins,
                catalogue=plain,
                prompts=tuple(f.item for s in admitted for f in s.prompts),
                agents=tuple(m.item for m in read if isinstance(m.item, Agent)),
                rewritten=False,
                indexes=MappingProxyType({}),
                files=MappingProxyType({m.file.uri: m for m in read}),
                folders=MappingProxyType(_folder_rows(read)),
                entries=self._rows(plain, owners),
                owners=owners,
                rules=_rule_entries(read),
            )
        rewrite = _Rewrite(chain, view.key, plugins)
        catalogue: dict[str, skills.Skill] = {}
        prompts: list[Prompt] = []
        agents: list[Agent] = []
        materials: list[_Material] = []
        # A rewritten build is the slow one (#99): it yields to the loop after each
        # item, so other requests, health checks included, are answered meanwhile.
        for served in admitted:
            for k, skill in served.catalogue.items():
                if (built := rewrite.skill(served, k, skill)) is not None:
                    catalogue[k] = built
                await anyio.lowlevel.checkpoint()
            for file in served.prompts:
                rewritten = rewrite.prompt(served, file)
                await anyio.lowlevel.checkpoint()
                if rewritten is None:
                    continue
                prompt, text = rewritten
                prompts.append(
                    prompt
                    if prefix is None
                    else _Prefixed(
                        **{f: getattr(prompt, f) for f in Prompt.model_fields},
                        inner=prompt,
                        prefix=prefix,
                        schemes=self._schemes_in(key),
                    )
                )
                materials.append(
                    _material(served, file, prompt, _as_served(file, text))
                )
            for file in served.agents:
                rewritten = rewrite.agent(served, file)
                await anyio.lowlevel.checkpoint()
                if rewritten is None:
                    continue
                agent, text = rewritten
                agents.append(agent)
                materials.append(_material(served, file, agent, _as_served(file, text)))
            for file in served.rules:
                rewritten = rewrite.rule(served, file)
                await anyio.lowlevel.checkpoint()
                if rewritten is None:
                    continue
                rule, text = rewritten
                materials.append(_material(served, file, rule, _as_served(file, text)))
        files = {m.file.uri: m for m in materials}
        folders = _folder_rows(materials)
        owners = _owners(admitted, catalogue, materials)
        indexes: dict[str, TextResource | None] = {}
        for served in admitted:
            for k in served.catalogue:
                if k in catalogue:
                    # Set whenever a plugin serves a skill (_providers).
                    assert self._skills is not None
                    indexes |= await rewrite.indexes(
                        served, k, catalogue[k], self._skills, owners
                    )
                    await anyio.lowlevel.checkpoint()
        indexes |= rewrite.file_indexes(folders, files)
        return _Build(
            admitted=plugins,
            catalogue=MappingProxyType(catalogue),
            prompts=tuple(prompts),
            agents=tuple(agents),
            rewritten=True,
            indexes=MappingProxyType(indexes),
            files=MappingProxyType(files),
            folders=MappingProxyType(folders),
            entries=self._rows(catalogue, owners),
            owners=owners,
            rules=_rule_entries(materials),
        )

    def _rows(
        self, catalogue: Mapping[str, skills.Skill], owners: Mapping[str, Plugin]
    ) -> tuple[skills.SkillFileResource, ...]:
        """Each skill's ``SKILL.md`` row, made from the build's own catalogue, rewritten
        or not, with the server's one skills provider, its ``_meta`` naming the plugin
        ``owners`` gives for it (PLUG-86). Without a provider there is no skill to
        list."""
        if self._skills is None:
            return ()
        return tuple(
            row.model_copy(update={"meta": _named(row.meta, row.uri, owners)})
            for row in skills._entries(self._skills, skills._manifests(catalogue))
        )

    def add(
        self,
        address: str | os.PathLike[str],
        namespace: str | None = None,
        manifest: Mapping[str, object] | None = None,
    ) -> Plugin:
        """A new set of the served plugins and the new one, served (PLUG-52)."""
        staging = self.plugin_set()
        for served in self.current:
            staging._carry(served)
        plugin = staging.add(address, namespace=namespace, manifest=manifest)
        self.serve(staging)
        return plugin

    def _load(
        self,
        address: str | os.PathLike[str],
        namespace: str | None,
        manifest: Mapping[str, object] | None,
        owners: dict[str, str],
    ) -> _Served:
        address = os.fspath(address)
        prefix = _namespace(namespace, self._server.name)
        try:
            self._check_first()
            loader = self._loader_for(address)
            try:
                root = loader.materialise(address)
            except PluginError:
                raise
            except (OSError, ValueError) as exc:
                raise PluginError(str(exc) or type(exc).__name__) from exc
            plugin = read_plugin(root, manifest)
            notes = list(plugin.components.notes)
            reader = self._reader
            read = self._read(
                replace(plugin, address=address, namespace=prefix),
                prefix,
                notes,
                owners,
                reader,
            )
        except PluginError as exc:
            raise PluginError(f"plugin {address} is not served: {exc}") from None
        for note in dict.fromkeys(notes):
            log.warning("plugin %s: %s", plugin.name, note)
        plugin = replace(
            plugin,
            address=address,
            namespace=prefix,
            components=replace(plugin.components, notes=tuple(notes)),
            skills=tuple(
                f"skill://{quote(key, safe='/')}/{skills.ENTRY}"
                for key in read.catalogue
            ),
            prompts=tuple(file.item.name for file in read.prompts),
            agents=tuple(file.item.name for file in read.agents),
            skipped=tuple(read.skipped),
            agent_files=tuple(AgentFile(f.item.name, f.path) for f in read.agents),
            rules=_by_name(read.rules),
        )
        prompts = tuple(read.prompts)
        agents = tuple(read.agents)
        rules = tuple(read.rules)
        return _Served(
            plugin=plugin,
            catalogue=dict(read.catalogue),
            skill_dirs=dict(read.skill_dirs),
            prompts=prompts,
            agents=agents,
            by_name=dict(read.by_name),
            prefix=read.prefix,
            reader=reader,
            read=plugin,
            read_prompts=prompts,
            read_agents=agents,
            rules=rules,
            read_rules=rules,
        )

    def _claim(
        self,
        claims: Sequence[tuple[str, str]],
        plugin: Plugin,
        seen: dict[str, Path],
        path: Path,
        skip: _Skip,
        owners: Mapping[str, str],
        *,
        files: bool = True,
    ) -> bool:
        """Whether every ``(key, what)`` of ``claims`` is free, recording them all
        only then, so a file skipped for one never holds another. The first held
        decides: refused when served, skipped when this plugin has it already, the
        warning naming both files when ``files``."""
        for key, what in claims:
            owner = owners.get(key)
            if owner is not None:
                raise PluginError(f"{what} is already served by plugin {owner}")
            if key in seen:
                first = seen[key]
                if files:
                    log.warning(
                        "%s is already served by %s; %s is skipped", what, first, path
                    )
                else:
                    log.warning(
                        "plugin %s: %s is skipped, served already", plugin.name, what
                    )
                skip(path, f"{what} is already served by {skip.relative(first)}")
                return False
        for key, _ in claims:
            seen[key] = path
        return True

    def _read(
        self,
        plugin: Plugin,
        prefix: str,
        notes: list[str],
        owners: Mapping[str, str],
        reader: CommandReader,
    ) -> _Read:
        base = plugin.root.resolve()
        parts = plugin.components
        seen: dict[str, Path] = {}
        skip = _Skip(base)

        catalogue: dict[str, skills.Skill] = {}
        skill_dirs: dict[str, str] = {}
        by_name: dict[str, str] = {}
        for folder in parts.skills:
            for path, location in _skill_folders(base, folder, notes):
                key = f"{prefix}/{path}"
                uri = f"skill://{quote(key, safe='/')}/{skills.ENTRY}"
                if not self._claim(
                    ((uri, uri),), plugin, seen, location, skip, owners, files=False
                ):
                    continue
                skill = skills._load_skill(location)
                where = location.relative_to(base).as_posix()
                where = "" if where == "." else where
                if not isinstance(skill, str):
                    skill = _with_includes(plugin, base, where, skill)
                if isinstance(skill, str):
                    skip(location, skill)
                    continue
                catalogue[key] = skill
                skill_dirs[key] = where
                by_name.setdefault(skill.name, uri)
        # The server is already a scope for prompts, agents and rules: only an explicit
        # namespace other than its own is a prefix, and only its first segment
        # (PLUG-63).
        own = prefix == self._server.name
        named = "" if own else prefix.split("/")[0] + "_"
        prompts: list[_File] = []
        for path, folders_in, place in _md_files(
            base, "commands", parts.commands, notes
        ):
            uri = _file_uri("prompt", prefix, place)
            if reason := _at_index(place, uri):
                log.warning("prompt %s is skipped: %s", path, reason)
                skip(path, reason)
                continue
            # Copilot's .prompt.md is the file type: x.prompt.md is x (PLUG-62).
            segments = (*folders_in, path.stem.removesuffix(".prompt"))
            name = named + "_".join(segments)
            if not all(_usable(part) for part in (*segments, name)):
                reason = f"prompt name {name!r} is not a usable name"
                log.warning("prompt %s is skipped: %s", path, reason)
                skip(path, reason)
                continue
            try:
                data = path.read_bytes()
                text = _decoded(data)
            except (OSError, UnicodeDecodeError) as exc:
                log.warning("prompt %s is skipped: %s", path, exc)
                skip(path, str(exc))
                continue
            inlined = _inlined(plugin, base, skip.relative(path), text, None)
            if inlined != text:
                text, data = inlined, inlined.encode("utf-8")
            prompt = _read_command(reader, text, skip.relative(path), name, plugin)
            if isinstance(prompt, str):
                log.warning("prompt %s is skipped: %s", path, prompt)
                skip(path, prompt)
                continue
            # The name first, so a file both clash on is skipped for it. Across plugins,
            # the set names and addresses prompts (PLUG-88).
            claims = ((f"prompt:{prompt.name}", f"prompt {prompt.name}"), (uri, uri))
            if self._claim(claims, plugin, seen, path, skip, {}):
                prompts.append(
                    _File(
                        path=skip.relative(path),
                        uri=uri,
                        data=data,
                        text=text,
                        item=_addressed_prompt(prompt, uri, text),
                        stem=path.stem,
                        folders=tuple(folders_in),
                        place=place,
                        read_name=prompt.name,
                    )
                )

        agents: list[_File] = []
        for path, segments, place in _md_files(base, "agents", parts.agents, notes):
            uri = _file_uri("agent", prefix, place)
            if reason := _at_index(place, uri):
                log.warning("agent file %s is skipped: %s", path, reason)
                skip(path, reason)
                continue
            try:
                data = path.read_bytes()
                text = _decoded(data)
            except (OSError, UnicodeDecodeError) as exc:
                log.warning("agent file %s is skipped: %s", path, exc)
                skip(path, str(exc))
                continue
            agent = parse_agent(text, by_name, named, stem=path.stem, folders=segments)
            if isinstance(agent, str):
                log.warning("agent file %s is skipped: %s", path, agent)
                skip(path, agent)
            elif self._claim(
                ((f"agent:{agent.name}", f"agent {agent.name}"), (uri, uri)),
                plugin,
                seen,
                path,
                skip,
                {},  # across plugins, the set names and addresses agents (PLUG-64)
            ):
                agents.append(
                    _File(
                        path=skip.relative(path),
                        uri=uri,
                        data=data,
                        text=text,
                        item=_addressed_agent(agent, uri),
                        stem=path.stem,
                        folders=tuple(segments),
                        place=place,
                        read_name=agent.name,
                    )
                )
        rules: list[_File] = []
        for path, segments, place in _rule_files(base, notes) if parts.rules else ():
            uri = _file_uri("rule", prefix, place)
            if reason := _at_index(place, uri):
                log.warning("rule %s is skipped: %s", path, reason)
                skip(path, reason)
                continue
            names = (*segments, path.stem)
            name = named + "_".join(names)
            if not all(_usable(part) for part in (*names, name)):
                reason = f"rule name {name!r} is not a usable name"
                log.warning("rule %s is skipped: %s", path, reason)
                skip(path, reason)
                continue
            try:
                data = path.read_bytes()
                text = _decoded(data)
            except (OSError, UnicodeDecodeError) as exc:
                log.warning("rule %s is skipped: %s", path, exc)
                skip(path, str(exc))
                continue
            rule = parse_rule(text, name)
            if isinstance(rule, str):
                log.warning("rule %s is skipped: %s", path, rule)
                skip(path, rule)
            elif self._claim(
                ((f"rule:{name}", f"rule {name}"), (uri, uri)),
                plugin,
                seen,
                path,
                skip,
                {},  # across plugins, the set names and addresses rules (RUL-9)
            ):
                rules.append(
                    _File(
                        path=skip.relative(path),
                        uri=uri,
                        data=data,
                        text=text,
                        item=rule,
                        stem=path.stem,
                        folders=tuple(segments),
                        place=place,
                    )
                )
        return _Read(
            catalogue, skill_dirs, prompts, agents, by_name, named, skip.skipped, rules
        )

    def _providers(self, served: tuple[_Served, ...], prepare: bool = False) -> None:
        # The first plugin with a skill brings the Skills extension (PLUG-20), the
        # first plugin the prompts provider, the files provider (PLUG-66), the agents
        # extension (PLUG-27), which binds resources/directory/read, ReadTheIndex
        # (PLUG-68), the resource tools (DLV-6), and the rules extension (RUL-15).
        if self._skills is None and (prepare or any(s.catalogue for s in served)):
            self._skills = _Skills(self)
            skills.serve(self._server, self._skills)
        if not served and not prepare:
            return
        if self._prompts is None:
            self._prompts = _Prompts(self)
            self._server.add_provider(self._prompts)
        if self._files is None:
            self._files = _Files(self)
            self._server.add_provider(self._files)
        self.serve_tools()
        if self._agents is None:
            self._agents = _Agents(self)
            self._server.add_extension(self._agents)
            self._server.add_middleware(
                AdvertiseLegacyExtensions({EXTENSION_ID: SETTINGS})
            )
            skills._read_the_index(self._server)
        # Its own guard: the rules extension does not depend on the agents one.
        if self._rules is None:
            self._rules = _Rules(self)
            self._server.add_extension(self._rules)
            self._server.add_middleware(
                AdvertiseLegacyExtensions({RULES_ID: self._rules.settings()})
            )
