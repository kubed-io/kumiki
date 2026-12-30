"""The health built-in, ``HealthComponent``, which serves ``/started``, ``/health`` and
``/ready``. ``kubed.http`` has the probes' models and logic."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from kubed.http.answers import Ready, Started, health_model
from kubed.http.probes import PROBE_PATHS, Probes, keyed, quiet_probes, seconds

from ..components.components import Component

if TYPE_CHECKING:
    from ..app import QuickMCP

__all__ = ["HealthComponent"]


class HealthComponent(Component):
    """The health built-in: the public ``/started``, ``/health`` and ``/ready`` probes.

    ``ready_timeout`` is the seconds each component's ``ready()`` gets, and
    ``ready_ttl`` the seconds an answer of ``/ready`` is reused (0 reuses none). Every
    server has one; a server that wants other timings passes its own in
    ``components=``, which takes the built-in's place.
    """

    name = "health"

    def __init__(self, *, ready_timeout: float = 5, ready_ttl: float = 2) -> None:
        self._ready_timeout = seconds("ready_timeout", ready_timeout, zero=False)
        self._ready_ttl = seconds("ready_ttl", ready_ttl, zero=True)
        self._mcp: QuickMCP | None = None
        self._owned: list[Any] = []
        self._probes: Any = None

    async def start(self, section: BaseModel | None) -> None:
        # Every lifespan answers /ready from its own run, not the last one's.
        if self._probes is not None:
            self._probes.reset()
        # A route another part put on a probe's path would be shadowed: refuse the boot.
        if self._mcp is None:
            return
        from .openapi import _refuse_served_twice

        _refuse_served_twice(self._mcp, PROBE_PATHS, self._owned, "health")

    def register(self, mcp: QuickMCP, section: BaseModel | None) -> None:
        from starlette.responses import JSONResponse, Response

        if self._mcp is not None and self._mcp is not mcp:
            raise ValueError(
                "this HealthComponent already serves another server's probes: "
                "give each server its own"
            )
        self._mcp = mcp
        from .openapi import _declare

        def live() -> bool:
            return mcp._live > 0

        def config() -> dict[str, Any] | None:
            held = mcp.connections
            return mcp._references.health(held._prefixes, held._registered)

        probes = self._probes = Probes(
            mcp._parts,
            name=mcp.server.name,
            version=mcp.server.version,
            live=live,
            config=config,
            ready_timeout=self._ready_timeout,
            ready_ttl=self._ready_ttl,
        )
        shape = health_model(
            {key: part.health_model for key, part, _ in keyed(mcp._parts)}
        )

        async def started(request: Any) -> Response:
            """Whether every component has started: 503 until it has."""
            up = live()
            return JSONResponse(
                {"status": "started" if up else "starting"},
                status_code=200 if up else 503,
            )

        async def health(request: Any) -> Response:
            """What each component reports; 200 for as long as the server serves."""
            return JSONResponse(probes.report())

        async def ready(request: Any) -> Response:
            """Whether every component can serve now: 503 when one has failed."""
            code, body = await probes.readiness()
            return JSONResponse(body, status_code=code)

        self._owned = [started, health, ready]
        _declare(
            mcp,
            "GET",
            "/started",
            started,
            response=Started,
            responses={503: ("Starting", Started)},
            public=True,
            tags=("probes",),
        )
        _declare(
            mcp,
            "GET",
            "/health",
            health,
            response=shape,
            public=True,
            tags=("probes",),
        )
        _declare(
            mcp,
            "GET",
            "/ready",
            ready,
            response=Ready,
            responses={503: ("Not ready", Ready)},
            public=True,
            tags=("probes",),
        )
        quiet_probes()
