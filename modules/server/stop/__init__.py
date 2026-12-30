"""The record of a server's stop, and the hook that makes it on uvicorn's signal."""

from __future__ import annotations

from .stop import Stop, stop_hook

__all__ = ["Stop", "stop_hook"]
