"""Endpoints: functions that answer a request, served by FastAPI."""

from __future__ import annotations

from .app import make_app
from .endpoints import Endpoint, delete, endpoint, get, patch, post, put

__all__ = ["Endpoint", "delete", "endpoint", "get", "make_app", "patch", "post", "put"]
