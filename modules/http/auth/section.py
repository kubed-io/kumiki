"""The keys ``auth`` and ``oidc`` of the config: who may ask the server."""

from __future__ import annotations

import json
from typing import Annotated, Any

from pydantic import SecretStr, field_validator, model_validator

from kubed.config import Config, Field, NoDecode, config

from .settings import AUTH, OIDC, why_not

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
    """What is set here stops the app for now, whatever it is."""

    issuer: str | None = _field("oidc.issuer")
    audience: Annotated[list[str], NoDecode] = _field("oidc.audience", [])
    jwks_uri: str | None = _field("oidc.jwks_uri")
    scopes: Annotated[list[str], NoDecode] = _field("oidc.scopes", [])
    roles: Annotated[list[str], NoDecode] = _field("oidc.roles", [])
    admin_roles: Annotated[list[str], NoDecode] = _field("oidc.admin_roles", [])
    roles_claim: str | None = _field("oidc.roles_claim")
    header: str | None = _field("oidc.header")

    @field_validator("audience", "scopes", "roles", "admin_roles", mode="before")
    @classmethod
    def _typed_by_a_person(cls, given: Any) -> Any:
        if not isinstance(given, str):
            return given
        if given.lstrip().startswith("["):
            return json.loads(given)
        return [each.strip() for each in given.split(",") if each.strip()]
