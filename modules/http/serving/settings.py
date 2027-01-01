"""The settings of the key ``server``, those of ``kubed.server``'s ``ServerSettings``.

They are said again because that class takes pydantic, which an app with no use for the
server would load for each command. A test holds the two together.
"""

from __future__ import annotations

from kubed.core.registry.later import Setting

SETTINGS = (
    Setting(
        *("server.host", str, "HOST", "--host"),
        "The address that the server listens on.",
        "127.0.0.1",
    ),
    Setting(
        *("server.port", int, "PORT", "--port"),
        "The port that the server listens on.",
        8000,
    ),
    Setting(
        *("server.graceful_timeout", float, "GRACEFUL_TIMEOUT", "--graceful-timeout"),
        "The seconds that what was asked has to finish in when the server stops. It is "
        "less when the app has less time left.",
        15,
    ),
    Setting(
        *("server.openapi", bool, "OPENAPI", "--openapi"),
        "Whether the server has its OpenAPI document, and the pages that show it.",
        True,
        kind="switch",
    ),
)
