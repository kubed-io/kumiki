"""Get resource: hands a URI to its scheme's resolver, and brings ``env://``."""

from __future__ import annotations

from .connections import Connection, ConnectionProvider, Connections

__all__ = ["Connection", "ConnectionProvider", "Connections"]
