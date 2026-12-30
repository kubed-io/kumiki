"""The routes a server declares, and the document ``kubed.http`` builds of them."""

from __future__ import annotations

import copy
import functools
import inspect
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, TypeVar

from starlette.routing import Route

from kubed.http.document import ToolSchemas, build_document
from kubed.http.document import as_json as _json  # noqa: F401  (generate's)
from kubed.http.document import as_yaml as _yaml  # noqa: F401  (generate's)
from kubed.http.routes import Error, Param, Shape, check_route  # noqa: F401  (re-exported)
from kubed.http.routes import NamedSchema as _ToolSchema
from kubed.http.routes import Route as _Route
from kubed.http.routes import Routes as _Routes  # noqa: F401  (app's)

if TYPE_CHECKING:
    from ..app import QuickMCP

__all__ = ["OpenAPI", "Param", "tool"]

F = TypeVar("F", bound=Callable[..., Any])


def tool(name: str) -> _ToolSchema:
    """The argument schema of the registered tool ``name``, for a route's ``body``."""
    return _ToolSchema(name)


def _declare(
    mcp: QuickMCP,
    method: str | Sequence[str],
    path: str,
    fn: F,
    **fields: Any,
) -> F:
    """Serves ``fn`` at ``path`` through ``custom_route`` and records it."""
    methods = check_route(mcp._routes, method, path, fields.get("parameters", ()))
    mcp.server.custom_route(
        path,
        methods=list(methods),
        include_in_schema=fields.get("include_in_schema", True),
    )(fn if fields.get("public", False) else _checked(mcp, fn))
    # The handler itself is recorded, so the check leaves the document as it was.
    mcp._routes.add(_Route(methods, path, fn, **fields))
    return fn


def _checked(mcp: QuickMCP, fn: F) -> F:
    """``fn``, run only for a request sign-in lets in (AUTH-13)."""
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def checked(request: Any) -> Any:
            from ..auth import signin as _signin

            denied = _signin.refused(mcp, request)
            return denied if denied is not None else await fn(request)

    else:
        # Starlette runs a plain handler in a thread; so does the check.

        @functools.wraps(fn)
        def checked(request: Any) -> Any:
            from ..auth import signin as _signin

            denied = _signin.refused(mcp, request)
            return denied if denied is not None else fn(request)

    return checked  # type: ignore[return-value]


def _refuse_served_twice(
    mcp: QuickMCP,
    paths: Collection[str],
    owned: Sequence[Any],
    owner: str,
    hint: str = "",
) -> None:
    """Raise ``ValueError`` for a route on ``paths`` that ``owned`` does not hold."""
    # One of the two places quick-mcp touches FastMCP's private list; `_unlisted` is the
    # other.
    for route in getattr(mcp.server, "_additional_http_routes", ()):
        path = getattr(route, "path", None)
        if path in paths and getattr(route, "endpoint", None) not in owned:
            methods = sorted(set(getattr(route, "methods", None) or ()) - {"HEAD"})
            method = methods[0] if methods else "GET"
            raise ValueError(
                f"route {method} {path} is served twice: "
                f"the {owner} built-in owns it{hint}"
            )


def _unlisted(mcp: QuickMCP) -> list[tuple[str, str]]:
    """``(methods, path)`` of each schema-listed HTTP route no ``route`` declared."""
    held = {r.endpoint for r in mcp._routes.routes}
    # The other place quick-mcp touches FastMCP's private list.
    return [
        # Starlette adds HEAD to a GET route; it isn't a method the route declared.
        (", ".join(sorted(set(route.methods or ()) - {"HEAD"})), route.path)
        for route in mcp.server._additional_http_routes
        if isinstance(route, Route)
        and route.endpoint not in held
        # A checked route serves a wrapper of the handler it recorded (`_checked`).
        and getattr(route.endpoint, "__wrapped__", None) not in held
        and route.include_in_schema
    ]


class _About(NamedTuple):
    """What a server's distribution says of it."""

    version: str | None
    summary: str | None
    license: str | None
    repository: tuple[str, str] | None


def _about(distribution: str | None) -> _About:
    """The distribution's version, summary, license expression and GitHub repository.

    A missing distribution, or None, gives Nones.
    """
    if distribution is None:
        return _About(None, None, None, None)
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import distribution as find

    from ..pyroscope import _github, _Unmappable

    try:
        dist = find(distribution)
    except PackageNotFoundError:
        return _About(None, None, None, None)
    meta = dist.metadata
    try:
        repository = _github(dist)
    except _Unmappable:
        repository = None
    return _About(
        dist.version or None,
        meta["Summary"],
        meta["License-Expression"],
        repository,
    )


_BEARER = {"type": "http", "scheme": "bearer"}


def _security(auth: Any) -> dict[str, dict[str, Any]]:
    """The security schemes ``auth`` implies, by name.

    A token verifier is ``bearer``, an OIDC proxy or ``OidcAuth``'s verifier ``oidc``, a
    ``MultiAuth`` the union of its server's and its verifiers', and any other provider
    ``bearer``.
    """
    if auth is None:
        return {}
    from fastmcp.server.auth import MultiAuth
    from fastmcp.server.auth.oidc_proxy import OIDCProxy

    from ..auth.oidc import OidcVerifier

    if isinstance(auth, MultiAuth):
        found: dict[str, dict[str, Any]] = {}
        for part in (auth.server, *auth.verifiers):
            found.update(_security(part))
        return found
    issuer = None
    if isinstance(auth, OIDCProxy):
        issuer = auth.oidc_config.issuer
    elif isinstance(auth, OidcVerifier):
        issuer = auth.issuer
    if issuer is not None:
        return {
            "oidc": {
                "type": "openIdConnect",
                "openIdConnectUrl": f"{str(issuer).rstrip('/')}"
                "/.well-known/openid-configuration",
            }
        }
    # A TokenVerifier, and any other provider: open call 5's fallback.
    return {"bearer": dict(_BEARER)}


class OpenAPI:
    """A server's OpenAPI 3.1 document, built from its routes and models."""

    def __init__(self, mcp: QuickMCP) -> None:
        self._mcp = mcp
        self._doc: dict[str, Any] | None = None
        self._built_at = -1

    async def document(self) -> dict[str, Any]:
        """The document, built on first call and again when the routes have changed."""
        registry = self._mcp._routes
        if self._doc is None or self._built_at != registry.version:
            version = registry.version
            self._doc = await self._build()
            self._built_at = version
        return copy.deepcopy(self._doc)

    def config_schema(self) -> dict[str, Any]:
        """The config's JSON Schema as the server composed it, a new dict each call.

        With a GitHub repository in the distribution's metadata it has an ``$id``.
        """
        schema = self._mcp._schema()
        repository = _about(self._mcp.distribution).repository
        if repository is None:
            return schema
        owner, name = repository
        return {
            "$id": f"https://raw.githubusercontent.com/{owner}/{name}"
            "/HEAD/generated/config.schema.json",
            **schema,
        }

    async def written(self) -> dict[str, Any]:
        """A copy of the document whose ``info.version`` is ``0.0.0``."""
        doc = copy.deepcopy(await self.document())
        doc["info"]["version"] = "0.0.0"
        return doc

    async def _tool(self, name: str) -> ToolSchemas | None:
        """The schemas of the registered tool ``name``, or None."""
        from fastmcp.exceptions import NotFoundError

        try:
            found = await self._mcp.get_tool(name)
        except NotFoundError:
            return None
        return None if found is None else (found.parameters, found.output_schema)

    async def _build(self) -> dict[str, Any]:
        mcp = self._mcp
        about = _about(mcp.distribution)
        return await build_document(
            mcp._routes,
            title=mcp.server.name,
            version=mcp.server.version,
            description=about.summary,
            license=about.license,
            servers=mcp._openapi_servers,
            security=_security(mcp.auth),
            tool=self._tool,
        )
