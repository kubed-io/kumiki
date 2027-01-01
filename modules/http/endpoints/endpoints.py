"""What is recorded for each endpoint, which ``kubed.http.api`` does."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Endpoint:
    """What answers one method on one path.

    It is in the container under both, as in ``container.names(Endpoint)``. So a
    module's counts where that is loaded, the app's own replaces it, and
    ``remove(Endpoint, "GET /metrics")`` or ``move`` are as for anything else.
    """

    method: str
    path: str
    function: Callable[..., Any]
    # FastAPI's own, such as status_code and tags.
    options: dict[str, Any]
