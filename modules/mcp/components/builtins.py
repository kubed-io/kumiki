"""The sections every server has, ``server``, ``telemetry``, ``delivery``,
``logging``, ``redis`` and ``store``, and the components that take them, with the
``openapi`` and ``health`` components, which have none.

``settings.config`` composes ``BUILTINS`` first in every config, so each server reads
them, and ``config_schema()`` shows them, with no ``QuickMCP``. A server changes one by
subclassing it under the same key. ``_builtin_components`` makes each server's own
components for them, registered and started before the server's. This module imports
no FastMCP.
"""

from __future__ import annotations

import functools
import logging
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import BaseModel, field_validator

from kubed.config import Config, Field, config
from kubed.store.connection import Redis, RedisSettings
from kubed.store.settings import StoreSettings
from kubed.telemetry.logs.logs import LOGS, LoggingSettings, Logs
from kubed.telemetry.signals.signals import (
    TelemetrySettings,
    _Signals,
    _start_line,
    _start_signals,
    log,
)

from .components import Component, Readiness

if TYPE_CHECKING:
    from ..app import QuickMCP
    from ..telemetry.metrics import _CallMetrics


@config("server")
class ServerSettings(Config):
    """What an HTTP transport serves with: ``QuickMCP.run()`` reads it off stdio.

    A server changes a default by subclassing it, marked ``@config("server")``, and
    restates ``Field(default, env=..., arg=...)`` on each field it changes: a field
    redefined without its names is refused. A server that serves its own OpenAPI
    document restates ``openapi = Field(False, env="OPENAPI", arg="--openapi")``.
    """

    host: str = Field(
        "127.0.0.1",
        doc="The address an HTTP transport listens on.",
        env="HOST",
        arg="--host",
    )
    port: int = Field(
        8000,
        doc="The port an HTTP transport listens on.",
        env="PORT",
        arg="--port",
    )
    graceful_timeout: float = Field(
        15,
        ge=0,
        doc=(
            "Seconds in-flight HTTP requests get to finish when the server stops; "
            "a stop by signal ends listen streams at once, a programmatic stop waits "
            "up to graceful_timeout for them. stdio doesn't read it."
        ),
        env="GRACEFUL_TIMEOUT",
        arg="--graceful-timeout",
    )
    openapi: bool = Field(
        True,
        doc="Whether the server serves its OpenAPI document and config schema.",
        env="OPENAPI",
        arg="--openapi",
    )


@config("delivery")
class DeliverySettings(Config):
    """The config's defaults for the delivery inputs: None leaves the built-in one.

    Each is a lax string, and ``max`` may be a whole number too, checked when the server
    is built: a value its input doesn't take is warned once and ignored, and the next
    level answers.
    """

    resources: str | None = Field(
        None,
        doc="Whether the client reads resources, on, or takes them as tools, off.",
        env="DELIVERY_RESOURCES",
        arg="--delivery-resources",
    )
    listed: str | None = Field(
        None,
        doc="What resources/list shows, a comma string of skills, prompts and agents.",
        env="DELIVERY_LISTED",
        arg="--delivery-listed",
    )
    via: str | None = Field(
        None,
        doc="How the client takes the plugins: mcp, extension or local.",
        env="DELIVERY_VIA",
        arg="--delivery-via",
    )
    max: str | int | None = Field(
        None,
        doc="How many skills a listing shows, a whole number or all for no cap; "
        "it counts skills only.",
        env="DELIVERY_MAX",
        arg="--delivery-max",
    )
    show: str | None = Field(
        None,
        doc="Tools listed whatever the client can take, a comma string of tool names; "
        "none for none.",
        env="DELIVERY_SHOW",
        arg="--delivery-show",
    )

    @field_validator("max", mode="before")
    @classmethod
    def _not_coerced(cls, value: object) -> object:
        """A bool or float is kept as text, which ``max`` warns and ignores: lax mode
        would coerce it to an int it isn't (``true`` to 1)."""
        return str(value) if isinstance(value, bool | float) else value


BUILTINS: tuple[type[BaseModel], ...] = (
    ServerSettings,
    TelemetrySettings,
    DeliverySettings,
    LoggingSettings,
    RedisSettings,
    StoreSettings,
)


class _ServerComponent(Component):
    """Takes ``server``, which ``QuickMCP.run()`` reads off stdio: it does nothing
    else."""

    section = ServerSettings


class TelemetryHealth(BaseModel):
    """The signals that are on."""

    signals: list[Literal["profiles", "otel"]]


def _call_metrics(settings: TelemetrySettings | None) -> _CallMetrics | None:
    """FastMCP's call metrics, with resource reads, when ``settings.otel``: imported
    only then.

    Never raises.
    """
    try:
        if settings is None or not settings.otel:
            return None
        from ..telemetry.metrics import _CallMetrics

        return _CallMetrics(user_id="omit")
    except Exception as error:  # noqa: BLE001  # TEL-6: logged by type only, never its text
        log.error(
            "Call metrics did not start; serving without them: %s",
            type(error).__name__,
        )
        return None


class _TelemetryComponent(Component):
    """Takes ``telemetry``: the call metrics at registration, the signals while serving.

    Off imports nothing: neither FastMCP's metrics nor a signal's package. Registration
    always keeps a ``subscriptions/listen`` stream out of the server spans (TEL-22).

    The lifespan may be entered again before an earlier entry has exited, so each
    start's handle is kept on a stack, None when another start owns the process's
    signals, and each stop takes one off. The owning handle is stopped by the last
    stop, whichever entry exits last.
    """

    section = TelemetrySettings
    health_model = TelemetryHealth

    def __init__(self, name: str) -> None:
        self._name = name
        self._signals: list[_Signals | None] = []

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        # A listen stream is the client's connection, not an operation (TEL-22): left
        # out of the server spans whatever the settings, as FastMCP traces under any
        # tracer provider.
        from ..telemetry.listen import _leave_listen_untraced

        _leave_listen_untraced(mcp.server)
        # Outermost, ahead of the scopes, to record what the client received, the
        # call slot's teardown included (TEL-16).
        metrics = _call_metrics(cast("TelemetrySettings | None", section))
        if metrics is not None:
            mcp.server.middleware.insert(0, metrics)
            # Inside the pin and the prefix, the one place a read's plain URI is seen.
            metrics.observe(mcp.server, mcp._plugins)

    async def start(self, section: BaseModel | None) -> None:
        # Never raises (TEL-6). None when another start owns the process's signals.
        settings = cast("TelemetrySettings | None", section)
        signals = _start_signals(self._name, settings)
        self._signals.append(signals)
        log.info("%s", _start_line(signals, settings))

    def health(self, section: BaseModel | None) -> TelemetryHealth:
        # A start another one owns the signals for holds None: it reports none.
        on: list[Literal["profiles", "otel"]] = []
        for signals in self._signals:
            if signals is None:
                continue
            if signals._profiles is not None and "profiles" not in on:
                on.append("profiles")
            if signals._otel is not None and "otel" not in on:
                on.append("otel")
        return TelemetryHealth(signals=on)

    async def stop(self) -> None:
        signals = self._signals.pop() if self._signals else None
        if signals is not None:
            signals.stop()


class _DeliveryComponent(Component):
    """Takes ``delivery``, which the server's resolver reads: it does nothing else."""

    section = DeliverySettings


class _LoggingComponent(Component):
    """Takes ``logging``, which ``QuickMCP`` and ``run()`` read: nothing else."""

    section = LoggingSettings

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        # One per process: two servers share it, and Inject[Logs] is it.
        mcp.singleton(Logs, instance=LOGS)


_DOCUMENT_PATHS = frozenset({"/openapi.yaml", "/openapi.json", "/config.schema.json"})


class _OpenAPIComponent(Component):
    """The ``OpenAPI`` singleton, and with ``server.openapi`` the public routes that
    serve the document and the config schema. It has no section: ``register`` keeps the
    switch for ``start``, which warns, once per path, of a route served with
    ``custom_route`` that the document leaves out (OAS-5), after refusing a route
    another part serves on one of its paths (OAS-11). Off, it checks and warns nothing.
    Its ``name`` keeps its health key ``openapi``.
    """

    name = "openapi"

    def __init__(self) -> None:
        self._mcp: QuickMCP | None = None
        self._on = False
        self._warned: set[str] = set()
        self._owned: list[Any] = []

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        from ..serving.openapi import OpenAPI, _declare, _yaml

        self._mcp = mcp
        mcp.singleton(OpenAPI, lambda: OpenAPI(mcp))
        self._on = cast(ServerSettings, mcp._provided[ServerSettings]).openapi
        if not self._on:
            return

        from starlette.responses import JSONResponse, Response

        async def api() -> OpenAPI:
            return cast(OpenAPI, await mcp._container.resolve(OpenAPI))

        async def openapi_yaml(request: Any) -> Response:
            """The OpenAPI document, as YAML."""
            return Response(
                _yaml(await (await api()).document()), media_type="application/yaml"
            )

        async def openapi_json(request: Any) -> Response:
            """The OpenAPI document, as JSON."""
            return JSONResponse(await (await api()).document())

        async def config_schema_json(request: Any) -> Response:
            """The config's JSON Schema, with the server's components' sections."""
            return JSONResponse(
                (await api()).config_schema(), media_type="application/schema+json"
            )

        _declare(
            mcp,
            "GET",
            "/openapi.yaml",
            openapi_yaml,
            response={"type": "string"},
            response_media_type="application/yaml",
            public=True,
        )
        _declare(
            mcp,
            "GET",
            "/openapi.json",
            openapi_json,
            response={"type": "object"},
            public=True,
        )
        _declare(
            mcp,
            "GET",
            "/config.schema.json",
            config_schema_json,
            response={"type": "object"},
            response_media_type="application/schema+json",
            public=True,
        )
        self._owned = [openapi_yaml, openapi_json, config_schema_json]

    async def start(self, section: BaseModel | None) -> None:
        if self._mcp is None or not self._on:
            return
        from ..serving.openapi import _refuse_served_twice, _unlisted

        _refuse_served_twice(
            self._mcp,
            _DOCUMENT_PATHS,
            self._owned,
            "openapi",
            "; set server.openapi false (OPENAPI=false) to serve your own",
        )
        for methods, path in _unlisted(self._mcp):
            if path in self._warned:
                continue
            self._warned.add(path)
            logging.getLogger("kubed.mcp.openapi").warning(
                "%s %s is served but not described: declare it with mcp.route, "
                "or pass include_in_schema=False",
                methods,
                path,
            )


class _RedisComponent(Component):
    """Takes ``redis``: registers the ``Redis`` singleton. Nothing connects, or imports
    a Redis module, until something asks it for a client."""

    section = RedisSettings

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        mcp.singleton(Redis)


class StoreHealth(BaseModel):
    """The store's engine and the prefix of every key it writes."""

    engine: str
    prefix: str


class _StoreComponent(Component):
    """Takes ``store``: registers the ``Store``, ``Bus`` and ``Inbox`` singletons.

    All take the section's engine and ``mcp.store_prefix``. The ``Store`` is built at
    start on a remote engine, which pings it; the ``Bus`` and ``Inbox`` are built on
    first use. Nothing is built for ``memory`` until a tool asks. The engine's module is
    imported when one is built, inside the factory. It reports its engine and prefix on
    ``/health``, and on a remote engine ``/ready`` pings the store.
    """

    section = StoreSettings
    health_model = StoreHealth

    def __init__(self) -> None:
        self._container: Any = None
        self._store: type | None = None
        self._prefix = ""

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        from kubed.store.bus.bus import Bus, _make_bus
        from kubed.store.engines import STORES
        from kubed.store.inbox.inbox import Inbox, _make_inbox
        from kubed.store.values.store import Store, _make_store

        settings = cast("StoreSettings", section)
        self._prefix = mcp.store_prefix
        self._container = mcp._container
        self._store = Store
        mcp.add_group(STORES)
        mcp.singleton(
            Store,
            functools.partial(_make_store, engine=settings.engine, prefix=self._prefix),
        )
        mcp.singleton(
            Bus,
            functools.partial(_make_bus, engine=settings.engine, prefix=self._prefix),
        )
        mcp.singleton(
            Inbox,
            functools.partial(_make_inbox, engine=settings.engine, prefix=self._prefix),
        )

    async def start(self, section: BaseModel | None) -> None:
        from kubed.store.engines import STORES

        engine = cast("StoreSettings", section).engine
        logging.getLogger("kubed.mcp.store").info(
            "store: %s, prefix %s", engine, self._prefix
        )
        if STORES.get(engine).remote:
            # Built here, so a failed ping fails the boot.
            await self._container.resolve(self._store)

    def health(self, section: BaseModel | None) -> StoreHealth:
        return StoreHealth(
            engine=cast("StoreSettings", section).engine, prefix=self._prefix
        )

    async def ready(self, section: BaseModel | None) -> Readiness | None:
        from kubed.store.engines import STORES

        engine = cast("StoreSettings", section).engine
        if not STORES.get(engine).remote:
            return None
        store = await self._container.resolve(self._store)
        await store._ping()
        return Readiness(status="ok")


def _builtin_components(
    name: str, health: Component | None = None
) -> tuple[Component, ...]:
    """The built-in components of the server named ``name``, made for it alone.

    ``health`` is the server's own ``HealthComponent``, which takes the built-in's
    place; None makes the default."""
    from ..serving.health import HealthComponent

    return (
        _ServerComponent(),
        _TelemetryComponent(name),
        _DeliveryComponent(),
        _LoggingComponent(),
        _OpenAPIComponent(),
        health if health is not None else HealthComponent(),
        _RedisComponent(),
        _StoreComponent(),
    )
