"""Logging is ``kubed.telemetry``'s: its names are re-exported here, with the loggers of
FastMCP, the MCP SDK and this library, which are handed to it.

This module imports no FastMCP, so the ``logging`` section can be declared and its
schema written without loading it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from kubed.telemetry.logs.logs import (  # noqa: F401  (re-exported)
    DEFAULT_FORMAT,
    LOGS,
    TRAFFIC_LOGGERS,
    ClientLevel,
    Level,
    LoggingSettings,
    Logs,
    _hand_in,
)
from kubed.telemetry.logs.logs import LIBRARY_LOGGERS as _SERVER_LOGGERS

__all__ = ["LoggingSettings", "Logs"]

# FastMCP and the MCP SDK put handlers and a level on their own loggers, as uvicorn
# does.
LIBRARY_LOGGERS = ("fastmcp", "mcp", *_SERVER_LOGGERS)
# Loggers that can write a call's arguments, which `levels` never opens below `at`.
HELD_LOGGERS = {
    "fastmcp.server.mixins.mcp_operations": logging.INFO,  # a call's arguments
    "mcp.server.sse": logging.INFO,  # each JSON-RPC body
    "fastmcp.server.context.to_client": logging.INFO,  # every ctx.log message
}
# Loggers whose records can quote a URL a client sent, userinfo and all: FastMCP writes
# ``Error reading resource '<uri>'`` on the first, a provider's failed lookup
# ``Error during get_resource('<uri>')`` on the second, and the plugin layer's failed
# pin carries the read's address in its traceback on the third. The library layer writes
# a hook's failure on the fourth, whose traceback can quote a URL the hook reached. A
# logger's filters see only its own records, never a child's, so the mask goes on the
# logger that writes it.
MASKED_LOGGERS = (
    "fastmcp.server.server",
    "fastmcp.server.providers.aggregate",
    "kubed.mcp.plugins",
    "kubed.mcp.resources",
)


def _a_provider_error(record: logging.LogRecord) -> bool:
    """FastMCP's provider error: a warning, with no traceback."""
    return record.getMessage().startswith("Error during ")


def _a_failure(record: logging.LogRecord) -> bool:
    """The plugin layer's pin failure, its one record with a traceback."""
    return bool(record.exc_info or record.exc_text)


# Of those, the loggers whose other lines name addresses with an ``@`` the mask would
# take for the end of userinfo, so only the record that can quote a sent URL is masked:
# FastMCP keys a component ``resource:skill://lib/guide/SKILL.md@`` in its duplicate
# warning, and the plugin layer names its own addresses (``agent://t/review@beta.md``).
_MASKED_ONLY: dict[str, Callable[[logging.LogRecord], bool]] = {
    "fastmcp.server.providers.aggregate": _a_provider_error,
    "kubed.mcp.plugins": _a_failure,
}


def _load_fastmcp() -> None:
    # FastMCP puts its Rich handler on import: the setup takes it off, so it must exist.
    import fastmcp  # noqa: F401


_hand_in(
    libraries=LIBRARY_LOGGERS,
    holds=HELD_LOGGERS,
    masks={name: _MASKED_ONLY.get(name) for name in MASKED_LOGGERS},
    load=_load_fastmcp,
)
