"""The config of a kubed-mcp server. ``kubed.config`` loads it, and is handed what every
server has: the built-in sections, the top-level ``transport``, the env vars no longer
read, and the components' sections.

It imports no FastMCP, so a config can be loaded and described without a server.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from kubed.config import Config, Field, Source
from kubed.config.composition import compose
from kubed.config.composition.compose import _Composition
from kubed.config.loading import hooks as _hooks
from kubed.config.loading import load
from kubed.config.loading.load import _Loaded
from kubed.config.schema.schema import _schema_of
from kubed.config.sections.builtins import _check_hooks

from ..components.builtins import BUILTINS
from ..components.components import Component, _components


def _builtin_sections() -> tuple[type[BaseModel], ...]:
    """The sections every server has, composed before its own."""
    return BUILTINS


class _Top(Config):
    """The top of the composed config: frozen, whatever the root section says, and
    holding the config's own items, which no section supplies."""

    model_config = ConfigDict(frozen=True)

    transport: Literal["stdio", "http", "sse", "streamable-http"] = Field(
        "stdio",
        doc="The transport FastMCP serves on.",
        env="TRANSPORT",
        arg="--transport",
    )


# The env vars a config no longer reads, each with what replaced it (CFG-21).
_REMOVED_ENV: dict[str, str] = {
    "STORE_URL": "set store.engine (STORE_ENGINE) and the redis section (REDIS_*)",
    "TASKS_URL": "the tasks run on the store's engine (STORE_ENGINE, REDIS_*)",
    "TASKS_NAME": "Docket is named <store prefix>-tasks (STORE_PREFIX)",
    "TASKS_CONCURRENCY": "pass TasksComponent(concurrency=...) in code",
    "TASKS_CHECK_INTERVAL": "pass TasksComponent(check_interval=...) in code",
    "TASKS_EXECUTION_TTL": "pass TasksComponent(execution_ttl=...) in code",
    "TASKS_ENCRYPTION_KEY": "pass TasksComponent(encryption_key=...) in code",
    "OPENAPI_ENABLED": "set server.openapi (OPENAPI)",
    "OPENAPI_TITLE": "the document's title is the server's name",
    "OPENAPI_DESCRIPTION": "the document's description is the distribution's summary",
    "OPENAPI_SERVERS": "call mcp.openapi_servers(...) in code",
    "HEALTH_READY_TIMEOUT": "pass HealthComponent(ready_timeout=...) in components=",
    "HEALTH_READY_TTL": "pass HealthComponent(ready_ttl=...) in components=",
}


def _compose(
    sources: Iterable[Iterable[type[BaseModel]]],
    *,
    hooked: frozenset[str] = frozenset(),
) -> _Composition:
    """The sections of every source composed after the built-in ones."""
    return compose._compose(
        sources, hooked=hooked, builtins=_builtin_sections(), top=_Top
    )


def _check_hook_mapping(
    hooks: Mapping[str, Callable[[Config], BaseModel]] | None,
) -> dict[str, Callable[[Config], BaseModel]]:
    """``hooks=`` as a dict, each key a built-in's and each value callable."""
    return _hooks._check_hook_mapping(hooks, _builtin_sections())


def _load(
    sources: Iterable[Iterable[type[BaseModel]]],
    values: Mapping[str, Any] | BaseModel | Iterable[BaseModel] | None,
    *,
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    hooks: Mapping[str, Callable[[Config], BaseModel]] | None = None,
    commands: AbstractSet[str] = frozenset(),
) -> _Loaded:
    """One config, loaded as ``kubed.config`` loads it, with the built-in sections,
    ``transport`` and the removed env vars."""
    return load._load(
        sources,
        values,
        argv=argv,
        environ=environ,
        hooks=hooks,
        commands=commands,
        builtins=_builtin_sections(),
        top=_Top,
        removed=_REMOVED_ENV,
    )


class LoadedConfig:
    """A server's loaded config, as ``load_config()`` returns it.

    Made by ``load_config()`` or ``Cli``, never by a server, and passed to
    ``QuickMCP(name, loaded=...)``. ``config`` is the validated config and ``sources``
    says where each of its values came from, by dotted path. Both are read-only. It
    builds one server: a second ``QuickMCP(loaded=...)`` given the same one raises
    ``TypeError``, as the two would share its component instances.
    """

    __slots__ = ("_built", "_components", "_loaded")

    def __init__(self, loaded: _Loaded, components: tuple[Component, ...]) -> None:
        self._loaded = loaded
        self._components = components
        self._built = False

    def _claim(self) -> None:
        """Marks this load as building a server, or raises if it already built one."""
        if self._built:
            raise TypeError(
                "loaded= builds one server, and this one already built a server: "
                "call load_config() again for another"
            )
        self._built = True

    @property
    def config(self) -> Config:
        """The loaded config: the root, with each section under its key."""
        return self._loaded.config

    @property
    def sources(self) -> Mapping[str, Source]:
        """Where each value came from, by dotted path. Read-only."""
        return self._loaded.sources

    @property
    def references(self) -> Mapping[str, str]:
        """Each reference as written, by its path below its item, in item order:
        read-only, and empty when the config holds none (CFG-29)."""
        return self._loaded.references.record


def load_config(
    *,
    sections: Iterable[type[BaseModel]] = (),
    components: Iterable[Component] = (),
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    config: Mapping[str, Any] | BaseModel | Iterable[BaseModel] | None = None,
    hooks: Mapping[str, Callable[[Config], BaseModel]] | None = None,
) -> LoadedConfig:
    """Loads a server's config before the server is built.

    Loads as ``QuickMCP(...)`` does with the same arguments, the built-in sections
    included, and raises what it raises, with the same text. It logs nothing and
    imports no FastMCP. Its result goes to ``QuickMCP(name, loaded=...)``, which
    reads no source again. Two ``HealthComponent`` instances in ``components=`` are a
    ``ValueError``.
    """
    checked = _checked_components(components)
    loaded = _load(
        [[c.section for c in checked if c.section is not None], sections],
        config,
        argv=argv,
        environ=environ,
        hooks=hooks,
    )
    return LoadedConfig(loaded, checked)


def _checked_components(components: Iterable[Component]) -> tuple[Component, ...]:
    """The components, checked, with at most one ``HealthComponent`` among them."""
    checked = _components(components)
    if checked:
        # Imported only here: the probes need anyio, which a bare load must not load.
        from ..serving.health import HealthComponent

        held = sum(isinstance(c, HealthComponent) for c in checked)
        if held > 1:
            raise ValueError(
                f"components= holds {held} HealthComponent instances: pass one, "
                "which takes the health built-in's place"
            )
    return checked


_BAD_HOOKED = "hooked= takes an iterable of built-in keys, such as ['server']"


def config_schema(
    *sections: type[BaseModel], hooked: Iterable[str] = ()
) -> dict[str, Any]:
    """The JSON Schema of the config that ``sections`` compose, without a server.

    The built-in sections are composed first and every registration rule applies, so a
    bad section raises what ``QuickMCP(sections=...)`` would. ``Field(doc=)`` appears as
    ``description``, ``env`` and ``arg`` as written, every field of a secret type as
    ``sensitive: true``, and a section that forbids unknown keys as
    ``additionalProperties: false``. The default of a sensitive field is left out, and
    so is any default that is a JSON object or sits on a model-typed field, which could
    hold one.

    ``hooked`` names the built-ins a server supplies through ``hooks=``, and composes as
    that server does: those sections stay in the schema, but their properties, at any
    depth, have no ``env`` or ``arg``, which aren't read, and their names aren't checked
    against the others. A model that a section not hooked reaches too keeps its names.

    Raises:
        TypeError: A section isn't a marked, strict pydantic model, an item's name or
            ``sensitive=True`` can't be used, or ``hooked`` isn't an iterable of keys.
        ValueError: Two sections claim one key, a key clashes with the root, two items
            declare one name, or a key of ``hooked`` isn't a built-in's.
    """
    if isinstance(hooked, (str, bytes)) or not isinstance(hooked, Iterable):
        raise TypeError(_BAD_HOOKED)
    keys = _check_hooks(hooked, "hooked=", _builtin_sections())
    return _schema_of(_compose([sections], hooked=keys), keys)
