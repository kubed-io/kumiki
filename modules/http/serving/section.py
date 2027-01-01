"""The key ``server`` of the config, as an HTTP server has it."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import field_validator

from kubed.config import Field, config
from kubed.server import ServerSettings


@config("server")
class HttpSettings(ServerSettings):
    """What any server on an address has, and the address that it is reached by."""

    public_url: str | None = Field(
        None,
        doc=(
            "The app's own address behind a proxy, such as "
            "https://weather.example.com. MCP is answered only when it is asked for by "
            "this name or a local one."
        ),
        env="PUBLIC_URL",
        arg="--public-url",
    )

    @field_validator("public_url")
    @classmethod
    def _is_an_address(cls, given: str | None) -> str | None:
        """Or a name without its scheme would be taken, and help nobody."""
        if given is None:
            return None
        url = urlsplit(given)
        url.port  # noqa: B018 - a ValueError when that is no number
        if url.scheme not in ("http", "https") or not url.hostname or "@" in url.netloc:
            raise ValueError("it has to be an address such as https://app.example.com")
        return given.rstrip("/")
