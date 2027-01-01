"""The settings of the key ``server``, those of ``HttpSettings`` in ``section.py``.

They are said again because that class takes pydantic, which an app with no use for the
server would load for each command. A test holds the two together.
"""

from __future__ import annotations

from kubed.core import Setting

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
    Setting(
        *("server.public_url", str | None, "PUBLIC_URL", "--public-url"),
        "The app's own address behind a proxy, such as https://weather.example.com. "
        "MCP is answered only when it is asked for by this name, a local one or one of "
        "allowed_hosts.",
        None,
    ),
    Setting(
        *("server.allowed_hosts", list[str], "ALLOWED_HOSTS", "--allowed-hosts"),
        "More host names that the app is asked by, such as that of its Service in a "
        "cluster: flows,*.tools.svc. A * alone is any.",
        [],
    ),
    Setting(
        *("server.allowed_origins", list[str], "ALLOWED_ORIGINS", "--allowed-origins"),
        "The pages from elsewhere that may ask the app in a browser, each as "
        "https://app.example.com. A * alone is any.",
        [],
    ),
)
