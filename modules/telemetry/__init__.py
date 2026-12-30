"""kubed-telemetry: the logging, traces, metrics and profiles of a Python process."""

from __future__ import annotations

from importlib.metadata import version

from .logs import LoggingSettings, Logs
from .signals import TelemetrySettings

__version__ = version("kubed-telemetry")

__all__ = ["LoggingSettings", "Logs", "TelemetrySettings"]
