"""The server: uvicorn with the FastAPI app, run by the core's ``serve``."""

from __future__ import annotations

from .assembling import Assembling

__all__ = ["Assembling"]
