"""The keys ``auth`` and ``oidc`` of the config: who may ask the server."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any

from pydantic import SecretStr, field_validator, model_validator

from kubed.config import Config, Field, NoDecode, config

from .settings import AUTH, OIDC, is_url, why_not

_DOCS = {each.path: each.doc for each in (*AUTH, *OIDC)}


def _field(path: str, default: Any = None) -> Any:
    name = path.replace(".", "_")
    arg = f"--{name.replace('_', '-')}"
    return Field(default, doc=_DOCS[path], env=name.upper(), arg=arg)


@config("auth")
class AuthSettings(Config):
    enabled: bool | None = _field("auth.enabled")
    token: SecretStr | None = _field("auth.token")
    previous_token: SecretStr | None = _field("auth.previous_token")

    @field_validator("token", "previous_token")
    @classmethod
    def _is_good(cls, given: SecretStr | None) -> SecretStr | None:
        if given is not None and (wrong := why_not(given.get_secret_value())):
            raise ValueError(wrong)
        return given

    @model_validator(mode="after")
    def _has_a_new_one(self) -> AuthSettings:
        if self.previous_token is not None and self.token is None:
            raise ValueError("auth.previous_token is set, and auth.token isn't")
        return self


@config("oidc")
class OidcSettings(Config):
    issuer: str | None = _field("oidc.issuer")
    audience: Annotated[list[str], NoDecode] = _field("oidc.audience", [])
    jwks_uri: str | None = _field("oidc.jwks_uri")
    scopes: Annotated[list[str], NoDecode] = _field("oidc.scopes", [])
    roles: Annotated[list[str], NoDecode] = _field("oidc.roles", [])
    admin_roles: Annotated[list[str], NoDecode] = _field("oidc.admin_roles", [])
    roles_claim: str = _field("oidc.roles_claim", "roles")
    header: str = _field("oidc.header", "Authorization")

    @field_validator("audience", "scopes", "roles", "admin_roles", mode="before")
    @classmethod
    def _typed_by_a_person(cls, given: Any) -> Any:
        if not isinstance(given, str):
            return given
        if given.lstrip().startswith("["):
            return json.loads(given)
        its = [each.strip() for each in given.split(",") if each.strip()]
        if given.strip() and not its:  # two texts that are missing, with a comma
            raise ValueError("there is nothing between the commas")
        return its

    @field_validator("issuer", "jwks_uri")
    @classmethod
    def _is_an_address(cls, given: str | None) -> str | None:
        if given is not None and not is_url(given):
            raise ValueError(
                "it has to be an address, with http or https and with no name of a user"
            )
        return given

    @field_validator("issuer")
    @classmethod
    def _names_one(cls, given: str | None) -> str | None:
        if given is not None and ("?" in given or "#" in given):
            raise ValueError("an issuer has no query and no fragment")
        return given

    @field_validator("scopes")
    @classmethod
    def _are_scopes(cls, given: list[str]) -> list[str]:
        """Somebody who knows OAuth writes them with a space between. They are sent in a
        header, so they have the characters that RFC 6749 gives them."""
        its = [each for one in given for each in one.split()]
        if not all(re.fullmatch(r"[!#-\[\]-~]+", each) for each in its):
            raise ValueError("a scope has no quote, no backslash and only ASCII")
        return its

    @field_validator("header")
    @classmethod
    def _is_a_header(cls, given: str) -> str:
        if not re.fullmatch(r"[\w!#$%&'*+.^`|~-]+", given, re.ASCII):
            raise ValueError("it has to be the name of a header")
        return given

    @model_validator(mode="after")
    def _is_whole(self) -> OidcSettings:
        others = ("audience", "jwks_uri", "scopes", "roles", "admin_roles")
        if self.issuer is not None:
            if not self.audience:
                raise ValueError(
                    "oidc.issuer is set, and oidc.audience isn't: a JWT for any other "
                    "app of the issuer would get in"
                )
        elif given := [name for name in others if getattr(self, name)]:
            raise ValueError(f"oidc.{given[0]} is set, and oidc.issuer isn't")
        return self
