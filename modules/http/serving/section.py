"""The key ``server`` of the config, as an HTTP server has it."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import field_validator

from kubed.config import Field, NoDecode, config
from kubed.server import ServerSettings

from .foreign import origin_of


@config("server")
class HttpSettings(ServerSettings):
    """What any server on an address has, and the address that it is reached by."""

    graceful_timeout: float = Field(
        15,
        ge=0,
        doc=(
            "The seconds that what was asked has to finish in when the server stops. "
            "What takes longer is cut off."
        ),
        env="GRACEFUL_TIMEOUT",
        arg="--graceful-timeout",
    )
    public_url: str | None = Field(
        None,
        doc=(
            "The app's own address behind a proxy, such as "
            "https://weather.example.com. MCP is answered only when it is asked for by "
            "this name, a local one or one of allowed_hosts."
        ),
        env="PUBLIC_URL",
        arg="--public-url",
    )
    allowed_hosts: Annotated[list[str], NoDecode] = Field(
        [],
        doc=(
            "More host names that the app is asked by, such as that of its Service in "
            "a cluster: flows,*.tools.svc. A * alone is any."
        ),
        env="ALLOWED_HOSTS",
        arg="--allowed-hosts",
    )
    allowed_origins: Annotated[list[str], NoDecode] = Field(
        [],
        doc=(
            "The pages from elsewhere that may ask the app in a browser, each as "
            "https://app.example.com. A * alone is any."
        ),
        env="ALLOWED_ORIGINS",
        arg="--allowed-origins",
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

    @field_validator("allowed_hosts", "allowed_origins", mode="before")
    @classmethod
    def _typed_by_a_person(cls, given: Any) -> Any:
        if not isinstance(given, str) or given.lstrip().startswith("["):
            return json.loads(given) if isinstance(given, str) else given
        return [each.strip() for each in given.split(",") if each.strip()]

    @field_validator("allowed_hosts")
    @classmethod
    def _are_names(cls, given: list[str]) -> list[str]:
        """An address in place of a name would match nothing, and nobody would know."""
        for each in given:
            if not re.fullmatch(r"[\w*.-]+(:\d+)?|\[[0-9a-fA-F:.]+\](:\d+)?", each):
                raise ValueError("each has to be a host name, such as flows.tools.svc")
        return given

    @field_validator("allowed_origins")
    @classmethod
    def _are_origins(cls, given: list[str]) -> list[str]:
        """As a browser sends one, which has no path."""
        origins = [each if each == "*" else origin_of(each) for each in given]
        for each, origin in zip(given, origins, strict=True):
            no_path = each == "*" or urlsplit(each).path in ("", "/")
            if origin is None or not no_path or "*" in origin[1:]:
                raise ValueError(
                    "each has to be where a page is from, such as "
                    "https://app.example.com, with no path"
                )
        return [each for each in origins if each]
