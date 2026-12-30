"""Measuring MCP calls: the call metrics, and a listen stream's place in the traces.

The ``telemetry`` section is ``kubed.telemetry``'s, and is re-exported here. Importing
it loads neither file beside this one: they work on FastMCP's calls.
"""

from __future__ import annotations

from kubed.telemetry.signals import TelemetrySettings

__all__ = ["TelemetrySettings"]
