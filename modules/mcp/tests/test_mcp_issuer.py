"""An issuer at ``/mcp`` too, and how a client finds it (SIGN-16, 21, 23, 26, 28, 39, 40)."""

from __future__ import annotations

import asyncio
import socket

import httpx2
import pytest
from an_issuer import AUDIENCE, Issuer, issuer_fixture, rsa_key  # noqa: F401
from fastmcp import Client
from fastmcp.client.auth import OAuth
from fastmcp.client.transports import StreamableHttpTransport
from test_mcp_auth import BOTH, TOKEN, _all_of_me, _post, _said, ask, make, serving  # noqa: F401

from kubed.mcp.serving.signed import WithAPage

pytestmark = pytest.mark.unit

PAGE = "/.well-known/oauth-protected-resource"


def _bearer(token):
    return {"authorization": f"Bearer {token}"}


def _sent(token):
    return ("authorization", f"Bearer {token}")


# --- One check for both doors ---------------------------------------------------------


def test_a_jwt_is_the_same_person_at_both_doors(make, serving, issuer):  # noqa: F811
    app, _ = make(BOTH)
    roles = {"realm_access": {"roles": ["editor"]}}
    words = "--oidc-roles-claim", "realm_access.roles", "--auth-token", TOKEN
    with serving(app, *issuer.words, *words) as url:
        token = issuer.sign(**roles)
        assert ask(url, _all_of_me, **_bearer(token)) == {"oidc u-1"}
        assert httpx2.get(f"{url}/me", headers=_bearer(token)).json() == "oidc u-1"
        assert ask(url, _all_of_me, **_bearer(TOKEN)) == {"token admin"}

        async def forget(client):
            call = client.call_tool("forget", {"region": "x"}, raise_on_error=False)
            return (await call).content[0].text

        assert ask(url, forget, **_bearer(token)) == "u-1 forgot x"
        needs = "this needs one of the roles editor"
        assert ask(url, forget, **_bearer(issuer.sign())) == needs

        async def told(client):
            return (await client.call_tool("slow")).data

        assert ask(url, told, **_bearer(token)) == ["u-1", "u-1", "u-1", ""]
    assert issuer.fetches == 1


def test_what_is_refused_is_refused_at_both(make, serving, issuer, caplog):  # noqa: F811
    app, module = make(BOTH)
    words = "--oidc-roles", "user", "--oidc-scopes", "acme", "--auth-token", TOKEN
    good = {"roles": ["user"], "scope": "acme"}
    public = "--public-url", "https://acme.example.com/apps"
    with serving(app, *issuer.words, *words, *public) as url:
        for token, status in {
            issuer.sign(**good): 200,
            issuer.sign(**good, aud="other"): 401,
            issuer.sign(**good, exp=1): 401,
            issuer.sign(**good, key=rsa_key()): 401,
            issuer.sign(**good, sub="admin"): 401,
            issuer.sign(roles=["other"], scope="acme"): 403,
            issuer.sign(roles=["user"], scope="other"): 403,
            TOKEN: 200,  # the admin has no scope, and needs none
            "x": 401,
        }.items():
            at_mcp = _post(url, "/mcp", _sent(token))
            at_api = httpx2.get(f"{url}/me", headers=_bearer(token))
            assert (at_mcp.status_code, at_api.status_code) == (status, status)
            if status == 401:
                assert 'error="invalid_token"' in at_mcp.headers["www-authenticate"]
                assert "Invalid" not in at_mcp.text.replace("Invalid token", "")
        lacks = _post(url, "/mcp", _sent(issuer.sign(roles=["user"])))
        assert lacks.headers["www-authenticate"] == (
            'Bearer error="insufficient_scope", scope="acme", '
            f'resource_metadata="https://acme.example.com{PAGE}/apps/mcp"'
        )
        assert "acme" in lacks.json()["detail"]
    assert module.SEEN == []


def test_an_issuer_that_is_down_is_a_503_at_both(make, serving, issuer):  # noqa: F811
    app, _ = make(BOTH)
    issuer.down = True
    words = "--public-url", "http://localhost:8000"
    with serving(app, *issuer.words, *words) as url:
        sent = _sent(issuer.sign())
        assert _post(url, "/mcp", sent).status_code == 503
        assert httpx2.get(f"{url}/me", headers=[sent]).status_code == 503
        # Where to sign in is told all the same.
        assert _post(url).status_code == 401
        assert httpx2.get(f"{url}{PAGE}/mcp", headers=[sent]).status_code == 200


def test_a_gateways_header_counts_at_both(make, serving, issuer):  # noqa: F811
    app, _ = make(BOTH)
    with serving(app, *issuer.words, "--oidc-header", "X-Gate-Jwt") as url:
        good = issuer.sign()
        assert ask(url, _all_of_me, **{"x-gate-jwt": good}) == {"oidc u-1"}
        other = {"x-gate-jwt": good, "authorization": "Bearer another"}
        assert ask(url, _all_of_me, **other) == {"oidc u-1"}
        assert _post(url, "/mcp", _sent(good)).status_code == 401
        two = [("x-gate-jwt", good), ("x-gate-jwt", good)]
        assert _post(url, "/mcp", *two).status_code == 401
        assert _post(url, "/mcp", ("x-forwarded-user", "admin")).status_code == 401


def test_behind_a_gateway_no_page_is_named(make, serving, issuer, caplog):  # noqa: F811
    app, _ = make(BOTH)
    words = *issuer.words, "--oidc-header", "X-Gate-Jwt"
    with serving(app, *words, "--public-url", "https://acme.example.com") as url:
        answer = _post(url, "/mcp")
        assert answer.status_code == 401
        assert "resource_metadata" not in answer.headers["www-authenticate"]
        assert httpx2.get(f"{url}{PAGE}/mcp").status_code == 404
    with serving(app, *words):
        assert not _said(caplog, "isn't told where to sign in")


# --- Where to sign in -----------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "/", "/apps/acme"])
@pytest.mark.parametrize("scopes", [[], ["--oidc-scopes", "acme,read"]])
def test_a_401_says_where_the_page_is(make, serving, issuer, path, scopes):  # noqa: F811
    app, _ = make(BOTH)
    public = f"https://acme.example.com{path}"
    words = *issuer.words, *scopes, "--public-url", public
    # FastMCP tells a page from elsewhere nothing, here as at /mcp, unless it is let in.
    origin = "https://inspector.example.com"
    with serving(app, *words, "--allowed-origins", origin) as url:
        where = f"{PAGE}{path.rstrip('/')}/mcp"
        for headers in ([], [_sent("x")], [_sent(issuer.sign(aud="x"))]):
            answer = _post(url, "/mcp", *headers)
            said = answer.headers["www-authenticate"]
            assert answer.status_code == 401
            assert f'resource_metadata="https://acme.example.com{where}"' in said
            assert ('scope="acme read"' in said) is bool(scopes)
            assert ("invalid_token" in said) is bool(headers)
        answer = httpx2.get(f"{url}{where}", headers={"origin": origin})
        page = answer.json()
        assert page["resource"] == f"{public.rstrip('/')}/mcp"
        assert page["authorization_servers"] == [issuer.url]
        assert page.get("scopes_supported") == (["acme", "read"] if scopes else None)
        assert page["resource_name"] == "acme"
        assert answer.headers["access-control-allow-origin"] in ("*", origin)
        # The API has no page, and says nothing of one.
        assert httpx2.get(f"{url}/me").headers["www-authenticate"] == "Bearer"
        for other in (f"{PAGE}/me", PAGE, "/.well-known/oauth-authorization-server"):
            assert httpx2.get(f"{url}{other}").status_code == 404
        assert issuer.fetches <= 1


@pytest.mark.parametrize(
    "issuer_url", ["https://sso.example.com", "https://sso.example.com/"]
)
async def test_the_page_has_the_issuer_letter_by_letter(issuer_url):
    made = WithAPage(issuer_url, "https://acme.example.com", [], "acme")
    (route,) = made.get_routes("/mcp")
    transport = httpx2.ASGITransport(app=route.endpoint)
    async with httpx2.AsyncClient(transport=transport) as http:
        page = (await http.get(f"https://acme.example.com{route.path}")).json()
    assert page["authorization_servers"] == [issuer_url]


def test_without_a_public_url_it_is_a_warning(make, serving, issuer, caplog):  # noqa: F811
    app, _ = make(BOTH)
    with serving(app, *issuer.words) as url:
        assert _post(url).headers["www-authenticate"].startswith("Bearer")
        assert "resource_metadata" not in _post(url).headers["www-authenticate"]
        assert httpx2.get(f"{url}{PAGE}/mcp").status_code == 404
        (line,) = _said(caplog, "isn't told where to sign in")
        assert "PUBLIC_URL" in line
    api = '@api.get("/me")\ndef me() -> str: return "x"'
    for source, words in ((api, issuer.words), (BOTH, ["--auth-token", TOKEN])):
        app, _ = make(source, name=f"app{len(source)}")
        with serving(app, *words):
            assert not _said(caplog, "isn't told where to sign in")


class _Browser(OAuth):
    """Somebody who signs in at once on the page that is opened."""

    async def redirect_handler(self, authorization_url):
        async def go():
            async with httpx2.AsyncClient() as http:
                back = (await http.get(authorization_url)).headers["location"]
                while True:
                    try:
                        await http.get(back)
                        return
                    except httpx2.ConnectError:  # the client doesn't listen there yet
                        await asyncio.sleep(0.05)

        self.opened = asyncio.create_task(go())


def _a_port():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        return taken.getsockname()[1]


@pytest.mark.parametrize("path", ["", "/", "/realms/main"])
def test_a_client_that_knows_the_address_alone_signs_in(make, serving, path):  # noqa: F811
    issuer = Issuer(path)
    issuer.metadata = {"jwks_uri": f"{issuer.origin}/certs"}
    issuer.grants = {"roles": ["editor"]}
    app, _ = make(BOTH)
    port = _a_port()
    public = f"http://localhost:{port}"
    words = "--oidc-issuer", issuer.url, "--oidc-audience", f"{public}/mcp"
    more = "--oidc-scopes", "acme", "--public-url", public, "--port", str(port)

    async def signing_in():
        transport = StreamableHttpTransport(f"{public}/mcp", auth=_Browser())
        async with Client(transport) as client:
            return (await client.call_tool("forget", {"region": "x"})).data

    try:
        with serving(app, *words, *more):
            assert asyncio.run(asyncio.wait_for(signing_in(), 30)) == "u-1 forgot x"
    finally:
        issuer.close()
    (asked,) = issuer.signed_in
    assert asked["resource"] == f"{public}/mcp"
    assert asked["scope"] == "acme"
    assert asked["code_challenge_method"] == "S256"


def test_no_jwt_is_in_the_log_of_mcp_either(make, serving, issuer, caplog):  # noqa: F811
    app, _ = make(BOTH)
    with serving(app, *issuer.words, "--log-level", "DEBUG") as url:
        tokens = [issuer.sign(), issuer.sign(key=rsa_key()), issuer.sign(aud="x")]
        for token in tokens:
            _post(url, "/mcp", _sent(token))
        ask(url, _all_of_me, **_bearer(tokens[0]))
    ours = [e for e in caplog.records if not e.name.startswith(("httpx", "httpcore"))]
    for each in ours:
        text = f"{each.getMessage()} {vars(each)}"
        assert not [t for t in tokens if t in text or t.split(".")[-1] in text], (
            each.name
        )
