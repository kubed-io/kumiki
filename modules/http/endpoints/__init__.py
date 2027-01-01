"""Endpoints: functions that answer a request, served by FastAPI."""

from __future__ import annotations

from .app import make_app
from .endpoints import Endpoint

__all__ = ["Endpoint", "make_app"]
