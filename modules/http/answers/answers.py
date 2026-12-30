"""The models of what the probes answer.

A document calls a class by its module and name when another model shares the name. So
each class here keeps the module it had in ``kubed.mcp``, and an app's document doesn't
change. That is why this file has no ``from __future__ import annotations``: pydantic
would look for the names in its annotations in that other module.
"""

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

_NAMED = "kubed.mcp.health"


class Readiness(BaseModel):
    """Whether a component can serve now: ``ok``, ``degraded`` or ``failed``."""

    __module__ = "kubed.mcp.components"

    status: Literal["ok", "degraded", "failed"]
    detail: str | None = None


class Started(BaseModel):
    """Whether every component has started."""

    __module__ = _NAMED

    status: Literal["starting", "started"]


class Ready(BaseModel):
    """Each component's readiness and the worst of them."""

    __module__ = _NAMED

    status: Literal["ok", "degraded", "failed"]
    components: dict[str, Readiness]


class HealthConfig(BaseModel):
    """The config's connections, and the references whose last read failed, counted
    by the item that holds each (HLT-11)."""

    __module__ = _NAMED

    connections: list[str]
    failed: dict[str, int]


class ComponentFailed(BaseModel):
    """What ``/health`` reports for a component whose ``health()`` failed."""

    __module__ = _NAMED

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
        __module__=_NAMED,
        __config__=ConfigDict(populate_by_name=True),
        **fields,
    )
    return create_model(
        "Health",
        __module__=_NAMED,
        status=(Literal["ok"], ...),
        name=(str, ...),
        version=(str, ...),
        components=(components, Field(...)),
        config=(HealthConfig | None, Field(None)),
    )
