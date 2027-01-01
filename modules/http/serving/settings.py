"""The setting ``server``: what the HTTP server listens on, and who may reach it."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from kubed.core import setting

from ..typed import listed


@setting("server")
class HttpSettings:
    """What the HTTP server listens on, and the address that it is reached by."""

    host: str = setting(
        default="127.0.0.1",
        doc="The address that the server listens on.",
        env="HOST",
        arg="--host",
    )
    port: int = setting(
        default=8000,
        doc="The port that the server listens on.",
        env="PORT",
        arg="--port",
    )
    graceful_timeout: float = setting(
        default=15.0,
        ge=0,
        doc="The seconds that what was asked has to finish in when the server stops. "
        "What takes longer is cut off.",
        env="GRACEFUL_TIMEOUT",
        arg="--graceful-timeout",
    )
    openapi: bool = setting(
        default=True,
        doc="Whether the server has its OpenAPI document, and the pages that show it.",
        env="OPENAPI",
        arg="--openapi",
    )
    public_url: str | None = setting(
        default=None,
        doc="The app's own address behind a proxy, such as "
        "https://weather.example.com. MCP is answered only when it is asked for by "
        "this name, a local one or one of allowed_hosts.",
        env="PUBLIC_URL",
        arg="--public-url",
    )
    allowed_hosts: list[str] = setting(
        default=[],
        doc="More host names that the app is asked by, such as that of its Service in "
        "a cluster: flows,*.tools.svc. A * alone is any.",
        read=listed,
        env="ALLOWED_HOSTS",
        arg="--allowed-hosts",
    )
    allowed_origins: list[str] = setting(
        default=[],
        doc="The pages from elsewhere that may ask the app in a browser, each as "
        "https://app.example.com. A * alone is any.",
        read=listed,
        env="ALLOWED_ORIGINS",
        arg="--allowed-origins",
    )

    def __init__(self) -> None:
        if self.public_url is not None:
            self.public_url = _address(self.public_url)
        for each in self.allowed_hosts:
            # An address in place of a name would match nothing, and nobody would know.
            if not re.fullmatch(r"[\w*.-]+(:\d+)?|\[[0-9a-fA-F:.]+\](:\d+)?", each):
                raise ValueError(
                    "each of allowed_hosts has to be a host name, such as "
                    "flows.tools.svc"
                )
        self.allowed_origins = [_origin(each) for each in self.allowed_origins]


def _address(given: str) -> str:
    """Or a name without its scheme would be taken, and help nobody."""
    url = urlsplit(given)
    try:
        good = url.port != 0 and url.hostname and "@" not in url.netloc
    except ValueError:  # the port is no number
        good = False
    if url.scheme not in ("http", "https") or not good:
        raise ValueError(
            "public_url has to be an address such as https://app.example.com"
        )
    return given.rstrip("/")


def _origin(given: str) -> str:
    """As a browser sends one, which has no path."""
    from .foreign import origin_of  # which takes starlette

    origin = given if given == "*" else origin_of(given)
    no_path = given == "*" or urlsplit(given).path in ("", "/")
    if not origin or not no_path or "*" in origin[1:]:
        raise ValueError(
            "each of allowed_origins has to be where a page is from, such as "
            "https://app.example.com, with no path"
        )
    return origin
