"""Endpoints: functions that answer a request, served by FastAPI."""

from __future__ import annotations

from .app import make_app
from .endpoints import delete, endpoint, get, patch, post, put

__all__ = ["delete", "endpoint", "get", "make_app", "patch", "post", "put"]
