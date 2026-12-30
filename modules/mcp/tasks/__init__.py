"""Background tasks: the component that runs them, and a call's heartbeat."""

from __future__ import annotations

from typing import Any

from . import tasks as _tasks
from .tasks import Beat, TasksComponent, heartbeat  # noqa: F401  (re-exported)

__all__ = ["Docket", "TasksComponent", "heartbeat"]


def __getattr__(name: str) -> Any:
    if name == "Docket":
        return _tasks.Docket
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
