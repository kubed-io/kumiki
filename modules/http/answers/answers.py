"""The models of what the probes answer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

__all__ = [
    "ComponentFailed",
    "HealthConfig",
    "Readiness",
    "Ready",
    "Started",
    "health_model",
]


class Readiness(BaseModel):
    """Whether a component can serve now: ``ok``, ``degraded`` or ``failed``."""

    status: Literal["ok", "degraded", "failed"]
    detail: str | None = None


class Started(BaseModel):
    """Whether every component has started."""

    status: Literal["starting", "started"]


class Ready(BaseModel):
    """Each component's readiness and the worst of them."""

    status: Literal["ok", "degraded", "failed"]
    components: dict[str, Readiness]


class HealthConfig(BaseModel):
    """The config's connections, and the references whose last read failed, counted
    by the item that holds each (HLT-11)."""

    connections: list[str]
    failed: dict[str, int]


class ComponentFailed(BaseModel):
    """What ``/health`` reports for a component whose ``health()`` failed."""

    status: Literal["failed"]
    detail: None = None


def health_model(keyed: Mapping[str, type[BaseModel] | None]) -> type[BaseModel]:
    """The ``/health`` answer: a ``components`` model with an optional field per key,
    and the optional ``config`` (HLT-11)."""
    # A key is only ever an alias: as a field name it could be private or shadow a
    # model attribute. A failed component reports ``ComponentFailed``, not its model.
    fields: dict[str, Any] = {
        f"c{n}": (
            (model if model is not None else dict[str, Any]) | ComponentFailed | None,
            Field(None, alias=key),
        )
        for n, (key, model) in enumerate(keyed.items())
    }
    components = create_model(
        "HealthComponents",
        __config__=ConfigDict(populate_by_name=True),
        **fields,
    )
    return create_model(
        "Health",
        status=(Literal["ok"], ...),
        name=(str, ...),
        version=(str, ...),
        components=(components, Field(...)),
        config=(HealthConfig | None, Field(None)),
    )
