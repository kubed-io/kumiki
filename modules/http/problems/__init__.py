"""What an error is for whoever asked over HTTP: a problem, as RFC 9457 has it."""

from __future__ import annotations

from .problem import InvalidPart, ProblemDetails

__all__ = ["InvalidPart", "ProblemDetails"]
