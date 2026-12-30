"""The request's headers and query, from ``kubed.mcp.delivery``."""

from __future__ import annotations

import sys
from importlib import import_module

from .delivery.request import Values, get_context, get_http_request, request_values

__all__ = ["Values", "get_context", "get_http_request", "request_values"]

# The module itself under its old path, so a patch of a name here reaches the code.
sys.modules[__name__] = import_module(".delivery.request", __package__)
