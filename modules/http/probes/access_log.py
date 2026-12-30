"""The probes stay out of uvicorn's access log."""

from __future__ import annotations

import logging

__all__ = ["PROBE_PATHS", "quiet_probes"]

# The probes' paths, whose access lines are left out of the log (HLT-6).
PROBE_PATHS = frozenset({"/started", "/health", "/ready"})


class _ProbeFilter(logging.Filter):
    """Drops uvicorn's access line for a probe's path."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            return args[2].split("?", 1)[0] not in PROBE_PATHS
        return True


def quiet_probes() -> None:
    """Adds the probes' filter to ``uvicorn.access``, once per process."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _ProbeFilter) for f in access.filters):
        access.addFilter(_ProbeFilter())
