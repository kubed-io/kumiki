"""The logic of ``/health`` and ``/ready``."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol, TypeVar

import anyio
from pydantic import BaseModel

from kubed.config.sections.section import _STAMP

from ..answers import Readiness

__all__ = ["Part", "Probes", "keyed", "seconds"]

# The name operators set levels by (LOG_LEVELS), so not this module's own.
log = logging.getLogger("kubed.mcp.health")

clock = time.monotonic


class Part(Protocol):
    """A part of a server that the probes ask."""

    name: str | None

    def health(self, section: Any) -> BaseModel | dict[str, Any] | None: ...

    async def ready(self, section: Any) -> Readiness | None: ...


P = TypeVar("P", bound=Part)


def keyed(
    parts: Sequence[tuple[P, BaseModel | None]],
) -> list[tuple[str, P, BaseModel | None]]:
    """Each component with its key: its ``name``, else its section's, else its class.

    A later component of a key already taken gets ``-2``, ``-3``.
    """
    taken: dict[str, int] = {}
    found: list[tuple[str, P, BaseModel | None]] = []
    for component, section in parts:
        key = component.name
        if key is None and section is not None:
            key = getattr(type(section), _STAMP, None)
        if key is None:
            key = type(component).__name__
        taken[key] = taken.get(key, 0) + 1
        if taken[key] > 1:
            key = f"{key}-{taken[key]}"
        found.append((key, component, section))
    return found


class Probes:
    """What ``/health`` and ``/ready`` answer for one server.

    ``live`` says whether every part has started, and ``config`` gives the ``config`` of
    ``/health``, or None to leave it out.
    """

    def __init__(
        self,
        parts: Sequence[tuple[Part, BaseModel | None]],
        *,
        name: str,
        version: str | None,
        live: Callable[[], bool],
        config: Callable[[], dict[str, Any] | None],
        ready_timeout: float,
        ready_ttl: float,
    ) -> None:
        self._parts = parts
        self._name = name
        self._version = version
        self._live = live
        self._config = config
        self._ready_timeout = ready_timeout
        self._ready_ttl = ready_ttl
        self._lock = anyio.Lock()
        self._cached: tuple[int, dict[str, Any]] | None = None
        self._ended = 0.0
        self._runs = 0

    def reset(self) -> None:
        """Forgets the last answer, so a new lifespan answers from its own."""
        self._cached = None

    def report(self) -> dict[str, Any]:
        components: dict[str, Any] = {}
        for key, component, section in keyed(self._parts):
            try:
                reported = component.health(section)
                if isinstance(reported, BaseModel):
                    reported = reported.model_dump(mode="json")
            except Exception as error:  # noqa: BLE001  # logged by type only, never its text
                log.error(
                    "%s health() raised %s",
                    type(component).__name__,
                    type(error).__name__,
                )
                components[key] = {"status": "failed", "detail": None}
                continue
            if reported is None:
                continue
            components[key] = reported
        answer = {
            "status": "ok",
            "name": self._name,
            "version": self._version,
            "components": components,
        }
        config = self._config()
        if config is not None:
            answer["config"] = config
        return answer

    async def readiness(self) -> tuple[int, dict[str, Any]]:
        """The ``/ready`` code and body: each ``ready()`` run at once, cached."""
        if not self._live():
            return 503, {"status": "failed", "components": {}}
        arrived = self._runs
        async with self._lock:
            # A run that ended since this probe arrived answers it, whatever the ttl.
            if self._cached is not None and (
                self._runs > arrived or clock() - self._ended < self._ready_ttl
            ):
                return self._cached
            answer = await self._run()
            self._cached = answer
            self._runs += 1
            self._ended = clock()
            return answer

    async def _run(self) -> tuple[int, dict[str, Any]]:
        timeout = self._ready_timeout
        results: dict[str, Readiness] = {}

        async def one(key: str, component: Part, section: Any) -> None:
            try:
                with anyio.move_on_after(timeout) as scope:
                    got = await component.ready(section)
                    if got is not None:
                        results[key] = (
                            got
                            if isinstance(got, Readiness)
                            else Readiness.model_validate(got)
                        )
                if scope.cancelled_caught:
                    log.error("%s ready() timed out", type(component).__name__)
                    results[key] = Readiness(
                        status="failed", detail=f"timed out after {timeout:g}s"
                    )
            except Exception as error:  # noqa: BLE001  # logged by type only, never its text
                log.error(
                    "%s ready() raised %s",
                    type(component).__name__,
                    type(error).__name__,
                )
                results[key] = Readiness(
                    status="failed", detail=f"raised {type(error).__name__}"
                )

        async with anyio.create_task_group() as tg:
            for key, component, section in keyed(self._parts):
                tg.start_soon(one, key, component, section)
        order = ("ok", "degraded", "failed")
        status = max(
            (r.status for r in results.values()), key=order.index, default="ok"
        )
        body = {
            "status": status,
            "components": {
                key: results[key].model_dump(mode="json")
                for key, _, _ in keyed(self._parts)
                if key in results
            },
        }
        return (503 if status == "failed" else 200), body


def seconds(name: str, value: object, *, zero: bool) -> float:
    """``value`` as seconds: above 0, or 0 or more when ``zero``."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(
            f"{name}= takes a number of seconds, got {type(value).__name__}"
        )
    # The first line catches NaN (it fails every comparison) and a value under the
    # bound, -inf and a huge negative int included; the second catches +inf.
    # Comparisons never overflow, even on a huge int.
    if not (value >= 0 if zero else value > 0) or value == math.inf:
        bound = "0 or more" if zero else "above 0"
        raise ValueError(
            f"{name}= must be a finite number of seconds"
            f"{',' if zero else ''} {bound}, got {value!r}"
        )
    # Past the bound but too big to hold: an int past a float.
    try:
        return float(value)
    except OverflowError:
        raise ValueError(f"{name}= is too large, got {value!r}") from None
