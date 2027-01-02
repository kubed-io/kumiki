"""The server: uvicorn with the FastAPI app, for the commands of ``kubed-server``."""

from __future__ import annotations

from .assembling import Assembling

__all__ = ["Assembling"]
