"""kubed-http: a server of endpoints on FastAPI, routes and their document, and probes.

Each public name but ``__version__`` is imported on first use, so an import loads only
what is used.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .answers import (
        ComponentFailed,
        HealthConfig,
        Readiness,
        Ready,
        Started,
        health_model,
    )
    from .document import (
        as_json,
        as_yaml,
        build_document,
    )
    from .endpoints import (
        Endpoint,
        delete,
        endpoint,
        get,
        make_app,
        patch,
        post,
        put,
    )
    from .probes import (
        PROBE_PATHS,
        Probes,
        quiet_probes,
    )
    from .problems import ProblemDetails
    from .routes import (
        Error,
        NamedSchema,
        Param,
        Route,
        Routes,
        Shape,
        check_route,
    )
    from .serving import Assembling

__version__ = version("kubed-http")

__all__ = [
    "PROBE_PATHS",
    "Assembling",
    "ComponentFailed",
    "Endpoint",
    "Error",
    "HealthConfig",
    "NamedSchema",
    "Param",
    "Probes",
    "ProblemDetails",
    "Readiness",
    "Ready",
    "Route",
    "Routes",
    "Shape",
    "Started",
    "as_json",
    "as_yaml",
    "build_document",
    "check_route",
    "delete",
    "endpoint",
    "get",
    "health_model",
    "make_app",
    "patch",
    "post",
    "put",
    "quiet_probes",
]

# The folder each name is in.
_HOMES = {
    **dict.fromkeys(
        (
            "ComponentFailed",
            "HealthConfig",
            "Readiness",
            "Ready",
            "Started",
            "health_model",
        ),
        "answers",
    ),
    **dict.fromkeys(("as_json", "as_yaml", "build_document"), "document"),
    **dict.fromkeys(
        (
            "Endpoint",
            "delete",
            "endpoint",
            "get",
            "make_app",
            "patch",
            "post",
            "put",
        ),
        "endpoints",
    ),
    "ProblemDetails": "problems",
    "Assembling": "serving",
    **dict.fromkeys(("PROBE_PATHS", "Probes", "quiet_probes"), "probes"),
    **dict.fromkeys(
        ("Error", "NamedSchema", "Param", "Route", "Routes", "Shape", "check_route"),
        "routes",
    ),
}


def __getattr__(name: str):
    if name not in _HOMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_HOMES[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
