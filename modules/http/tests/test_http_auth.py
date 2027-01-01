"""The token of a server, and what it closes (SIGN-1 to SIGN-15, SIGN-32 to SIGN-45)."""

from __future__ import annotations

import hmac
import logging
import socket
import subprocess
import sys

import httpx2
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from kubed.config import Key
from kubed.core import Container
from kubed.core.errors import Misconfigured, Miswired
from kubed.http.auth.section import AuthSettings, OidcSettings
from kubed.http.auth.settings import AUTH, OIDC

pytestmark = pytest.mark.unit

TOKEN = "0123456789abcdef0123456789abcdef"
OLD = "fedcba9876543210fedcba9876543210"
SENT = {"authorization": f"Bearer {TOKEN}"}

ME = """
@api.get("/me")
async def me(who: Principal) -> str:
    return f"{who.kind} {who.subject} {who.admin}"

@api.get("/hello")
@public
def hello(who: Principal) -> str: return f"hello {who.subject}"
"""


def _get(http, path="/me", *headers, **more):
    return http.get(path, headers=[*headers, *more.items()])


def _bearer(token, name="authorization"):
    return name, f"Bearer {token}"


# --- On, and off ----------------------------------------------------------------------


def test_with_nothing_set_everybody_is_the_admin(app_of, served, said):
    app, _ = app_of(ME)
    with served(app) as http:
        assert http.get("/me").json() == "anonymous anonymous True"
        assert _get(http, "/me", _bearer("whatever")).json().startswith("anonymous")
        assert http.get("/hello").json() == "hello anonymous"
    assert said("sign-in") == ["sign-in: off"]
    assert not [each for each in said("admin") if "127.0.0.1" in each]


def test_a_token_that_is_set_is_enough(app_of, served, said, monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", TOKEN)
    app, _ = app_of(ME)
    with served(app) as http:
        assert http.get("/me").status_code == 401
        assert http.get("/me", headers=SENT).json() == "token admin True"
        assert http.get("/hello").json() == "hello nobody"
        assert http.get("/hello", headers=SENT).json() == "hello admin"
        assert _get(http, "/hello", _bearer("x")).json() == "hello nobody"
    assert said("sign-in") == ["sign-in: token"]


@pytest.mark.parametrize(
    ("words", "says"),
    [
        (["--auth-enabled"], "set auth.token, by AUTH_TOKEN"),
        (["--auth-previous-token", OLD], "auth.token isn't"),
        (["--auth-token", "short"], "openssl rand -hex 32"),
        (["--auth-token", "a b" * 10], "with no space"),
        (["--auth-token", "\u00e9" * 20], "letters, digits and signs"),
        (["--auth-token", "file:///nowhere/token"], "auth.token"),
        (["--oidc-issuer", "https://sso.example.com"], "oidc.audience isn't"),
        (["--oidc-audience", "acme", "--auth-token", TOKEN], "oidc.audience"),
        (["--oidc-admin-roles", "boss"], "oidc.admin_roles"),
        (["--oidc-header", "X Jwt"], "oidc.header"),
        (["--public-url", "https://acme.example.com"], "AUTH_ENABLED=false"),
        (["--allowed-origins", "*"], "AUTH_ENABLED=false"),
    ],
)
def test_half_of_it_ends_the_start(app_of, starts, words, says):
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=says) as failed:
        starts(app, *words)
    told = f"{failed.value} {failed.value.detail}"
    for secret in (OLD, TOKEN, "short", "a b", "\u00e9"):
        assert secret not in told
    assert app.report(failed.value) == 2


ALONE = ("OIDC_AUDIENCE", "OIDC_SCOPES", "OIDC_ROLES", "OIDC_ADMIN_ROLES")


@pytest.mark.parametrize("name", ALONE)
def test_an_issuers_settings_are_heard_wherever_they_are_set(
    app_of, starts, monkeypatch, name
):
    monkeypatch.setenv(name, "x")
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=r"oidc\.issuer isn't"):
        starts(app)


def test_an_issuer_in_the_config_file_is_heard(app_of, starts, tmp_path):
    file = tmp_path / "config.yaml"
    file.write_text("oidc:\n  issuer: https://sso.example.com\n")
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=r"oidc\.issuer"):
        starts(app, "--config-file", str(file))


def test_a_blank_token_is_none_and_is_said(app_of, starts, served, said, monkeypatch):
    for blank in ("", "  "):
        monkeypatch.setenv("AUTH_TOKEN", blank)
        app, _ = app_of(ME)
        with served(app) as http:
            assert http.get("/me").json().startswith("anonymous")
        assert said("AUTH_TOKEN is there and blank")
    with pytest.raises(Misconfigured, match="which is there and blank"):
        starts(app, "--auth-enabled")


@pytest.mark.parametrize("how", ["env", "file"])
def test_nothing_behind_a_reference_is_not_open(
    app_of, starts, monkeypatch, tmp_path, how
):
    """Somebody meant a token to be there."""
    (tmp_path / "token").write_text("\n")
    monkeypatch.setenv("OTHER", " ")
    given = {"env": "env://OTHER", "file": f"file://{tmp_path}/token"}[how]
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=r"auth\.token"):
        starts(app, "--auth-token", given)


def test_reached_by_others_is_a_warning_and_meant_is_none(app_of, served, said):
    app, _ = app_of(ME)
    with served(app, "--host", "0.0.0.0") as http:
        assert http.get("/me").status_code == 200
    (line,) = said("whoever reaches 0.0.0.0")
    assert "AUTH_TOKEN" in line and "AUTH_ENABLED=false" in line
    meant = "--no-auth-enabled", "--public-url", "https://acme.example.com"
    with served(app, "--host", "0.0.0.0", *meant) as http:
        assert http.get("/me").status_code == 200
    assert not said("whoever reaches")
    assert said("sign-in") == ["sign-in: off, as it is meant"]
    for local in ("http://localhost:8000", "http://127.0.0.1", "http://[::1]:80"):
        with served(app, "--public-url", local) as http:
            assert http.get("/me").status_code == 200


def test_what_is_for_everybody_anyway_is_no_warning(app_of, served, said):
    """An app with probes alone, or whose endpoints are all public."""
    every = '@api.get("/open")\n@public\nasync def opened() -> int: return 1'
    app, _ = app_of(every)
    with served(app, "--host", "0.0.0.0") as http:
        assert http.get("/open").json() == 1
    assert not said("whoever reaches")
    hooked = (
        "@hook(Assembling)\nasync def more(made: Assembling):\n"
        '    made.app.add_route("/raw", lambda r: PlainTextResponse("x"))'
    )
    for other in (ME, hooked):
        app, _ = app_of(f"{every}\n{other}", name=f"more{len(other)}")
        with served(app, "--host", "0.0.0.0"):
            assert said("whoever reaches")


def test_meant_to_be_off_goes_before_a_token(app_of, served, monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", TOKEN)
    app, _ = app_of(ME)
    with served(app, "--no-auth-enabled") as http:
        assert http.get("/me").json() == "anonymous anonymous True"


def test_what_serves_no_http_reads_none_of_it(app_of, monkeypatch, capsys):
    monkeypatch.setenv("AUTH_TOKEN", "short")
    monkeypatch.setenv("OIDC_ISSUER", "nonsense")
    app, module = app_of(
        """
        @command
        def me(who: Principal) -> str: return who.kind
        @worker(every=60)
        async def go(who: Principal, run: Run):
            SEEN.append(who.kind)
            run.stop()
        @command
        async def work(workers: Workers): await workers.run()
        """
    )
    assert app.run("me") == 0
    assert capsys.readouterr().out == "anonymous\n"
    assert app.run("work") == 0
    assert module.SEEN == ["anonymous"]


def test_two_apps_in_one_process_are_each_its_own(app_of, served):
    shared = ME + "\n@api.get('/made')\nasync def made(who: Principal): return who.kind"
    first, _ = app_of(shared, name="first")
    second, _ = app_of(shared, name="second")
    logging.getLogger("kubed.http").setLevel(logging.INFO)
    with served(first, "--auth-token", TOKEN) as closed:
        with served(second) as opened:
            assert opened.get("/me").json() == "anonymous anonymous True"
            assert closed.get("/me").status_code == 401
            assert opened.get("/made").json() == "anonymous"
        assert closed.get("/me").status_code == 401
        assert closed.get("/me", headers=SENT).status_code == 200


# --- The token ------------------------------------------------------------------------


@pytest.fixture
def closed(app_of, served):
    app, _ = app_of(ME)
    with served(app, "--auth-token", TOKEN) as http:
        yield http


def test_only_one_bearer_header_counts(closed, said):
    good = [
        [_bearer(TOKEN)],
        [("Authorization", f"bearer {TOKEN}")],
        [("AUTHORIZATION", f"BEARER   {TOKEN}")],
    ]
    for headers in good:
        assert _get(closed, "/me", *headers).status_code == 200, headers
    bad = [
        [],
        [("authorization", TOKEN)],
        [("authorization", f"Basic {TOKEN}")],
        [("authorization", f"Bearer{TOKEN}")],
        [("authorization", f"Bearer\t{TOKEN}")],
        [("authorization", "Bearer")],
        [_bearer(TOKEN[:-1])],
        [_bearer(TOKEN + "x")],
        [_bearer(TOKEN.upper())],
        [_bearer(f'"{TOKEN}"')],
        [_bearer(TOKEN), _bearer(TOKEN)],
        [_bearer(TOKEN), _bearer("other")],
        [_bearer("other"), _bearer(TOKEN)],
        [_bearer(f"{TOKEN}, Bearer other")],
        [_bearer(TOKEN, "x-authorization")],
        [_bearer(TOKEN, "proxy-authorization")],
        [("cookie", f"token={TOKEN}; authorization=Bearer {TOKEN}")],
        [("x-forwarded-user", "admin"), ("x-forwarded-email", "ann@example.com")],
    ]
    for headers in bad:
        assert _get(closed, "/me", *headers).status_code == 401, headers
    for query in ("access_token", "token", "authorization"):
        assert closed.get("/me", params={query: TOKEN}).status_code == 401
    assert said("more than one Authorization header")
    for empty in (
        "Authorization: Bearer ",
        "Authorization:",
        f"Authorization: {TOKEN}",
    ):
        assert _raw(closed, "/me", empty) == 401


def test_what_is_not_ascii_is_refused_and_no_error(closed, said):
    for sent in (b"Bearer \xe9\xff", "Bearer é".encode(), b"Bearer " + b"\x80" * 32):
        assert _get(closed, "/me", (b"authorization", sent)).status_code == 401
    assert not said("was answered with 5")


def test_two_tokens_while_clients_change(app_of, served, said):
    app, _ = app_of(ME)
    both = "--auth-token", TOKEN, "--auth-previous-token", OLD
    with served(app, *both) as http:
        for token in (TOKEN, OLD, OLD, TOKEN):
            assert _get(http, "/me", _bearer(token)).json() == "token admin True"
    assert said("previous_token") == ["auth.previous_token is still in use"]


def test_both_are_compared_whichever_it_is(monkeypatch):
    from starlette.datastructures import Headers

    from kubed.http.auth import sign_in

    seen = []
    real = hmac.compare_digest
    monkeypatch.setattr(
        hmac, "compare_digest", lambda *two: seen.append(two) or real(*two)
    )
    by = sign_in.ByToken(AuthSettings(token=TOKEN, previous_token=OLD))
    for token in (TOKEN, OLD, "x"):
        assert sign_in.bearer(Headers({"authorization": f"Bearer {token}"})) == (
            token,
            None,
        )
        assert by._is_ours(token) is (token != "x")
        assert seen == [(token.encode(), each.encode()) for each in (TOKEN, OLD)]
        seen.clear()


def test_a_token_in_a_file_is_read_each_time(app_of, served, said, tmp_path):
    file = tmp_path / "token"
    file.write_text(f"{TOKEN}\n")
    app, _ = app_of(ME)

    def status(token):
        return _get(http, "/me", _bearer(token)).status_code

    with served(app, "--auth-token", f"file://{file}") as http:
        assert (status(TOKEN), status(OLD)) == (200, 401)
        file.write_text(OLD)
        assert (status(TOKEN), status(OLD)) == (401, 200)
        for bad in ("x", "", "two words that are long enough"):
            file.write_text(bad)  # it would have stopped the start
            assert (status(bad or "-"), status(OLD)) == (401, 401), bad
            assert _raw(http, "/me", "Authorization: Bearer ") == 401
        file.unlink()
        assert (status(TOKEN), status(OLD), status("-")) == (401, 401, 401)
        file.write_text(TOKEN)
        assert status(TOKEN) == 200
        file.unlink()
        assert status(TOKEN) == 401
    assert len(said("nobody gets in by auth.token")) == 2  # once until it changes
    assert not [each for each in said("") if TOKEN in each or OLD in each]


# --- What is closed -------------------------------------------------------------------

ALL = """
import pathlib
from starlette.applications import Starlette
from starlette.endpoints import HTTPEndpoint
from starlette.routing import Mount, Route

async def plain(request): SEEN.append(request.url.path); return PlainTextResponse("in")

@api.get("/me")
async def me(): SEEN.append("me"); return "in"
@api.get("/open/{name:path}")
@public
async def files(name: str): return name
@api.get("/open/secret")
async def secret(): SEEN.append("secret"); return "in"
@api.get("/both")
@public
async def both(): return "in"
@api.delete("/both")
async def wipe(): SEEN.append("wiped"); return "in"
@api.head("/heads") if hasattr(api, "head") else api.endpoint("HEAD", "/heads")
async def heads(): SEEN.append("heads")

class Page(HTTPEndpoint):
    async def get(self, request): return PlainTextResponse("in")

router = APIRouter()
@router.get("/one")
async def one(): return "in"
@router.get("/two")
@public
async def two(): return "in"
inner = APIRouter()
@inner.get("/three")
@public
async def three(): return "in"
@inner.get("/four")
async def four(): return "in"
router.include_router(inner, prefix="/deep")

async def _live(ws: WebSocket):
    await ws.accept(); await ws.send_text("in"); await ws.close()
async def live(ws: WebSocket): await _live(ws)
@public
async def heard(ws: WebSocket): await _live(ws)

@hook(Assembling)
def more(http: Assembling):
    app, here = http.app, str(pathlib.Path(__file__).parent)
    app.add_route("/hooked", plain)
    app.add_route("/page", Page)
    app.add_route("/open-page", public(type("Open", (Page,), {})))
    app.add_api_websocket_route("/live", live)
    app.add_api_websocket_route("/heard", heard)
    app.mount("/folder", StaticFiles(directory=here))
    app.mount("/pages", public(StaticFiles(directory=here)))
    app.include_router(router, prefix="/router")
    app.include_router(public(APIRouter(routes=[Route("/r", plain)])), prefix="/whole")
    sub = FastAPI()
    sub.add_api_route("/closed", lambda: "in")
    sub.add_api_route("/opened", public(lambda: "in"))
    app.mount("/sub", sub)
    app.host("other.example.com", Starlette(routes=[Route("/host", plain)]))
    app.add_route("/.well-known/thing", plain)
    app.frontend("/front", directory=here)
"""


@pytest.fixture
def everything(app_of, served):
    app, module = app_of(ALL)
    with served(app, "--auth-token", TOKEN) as http:
        yield http, module.SEEN, app


@pytest.mark.parametrize(
    "path",
    ["/me", "/hooked", "/page", "/folder/main.py", "/folder/", "/folder", "/router/one",
     "/router/deep/four", "/sub/closed", "/sub/docs", "/sub/openapi.json", "/sub",
     "/open/secret", "/front/main.py", "/front", "/nowhere", "/", "//me", "/me/", "/ME",
     "//", "/./me", "/open/../me/x/..", "/me%2F", "/me%00", "/me;x", "/hello/../me",
     "/.well-known", "/heads"],
)  # fmt: skip
def test_what_does_not_say_that_it_is_public_is_closed(everything, path):
    http, seen, _ = everything
    if path == "/open/../me/x/..":  # as it is sent, and not as a client tidies it up
        assert _raw(http, "/open/secret") == 401
        assert _raw(http, "/folder/../me") == 401
        assert _raw(http, "/pages/../me") == 404  # a folder leads nowhere else
        assert _raw(http, "/open/../me") == 200  # a part of the name, for the endpoint
        assert _raw(http, "/me/../open/x") == 401
        assert _raw(http, "http://evil.example.com/me") == 401
    else:
        for method in ("GET", "HEAD", "OPTIONS", "POST", "DELETE", "TRACE", "PURGE"):
            answer = http.request(method, path)
            assert answer.status_code == 401, method
            assert answer.headers["www-authenticate"] == "Bearer"
    assert seen == []


def _raw(http, target, *headers):
    """The status, for a path that no client would send like that."""
    url = http.base_url
    with socket.create_connection((url.host, url.port), 5) as raw:
        lines = [f"GET {target} HTTP/1.1", f"Host: {url.host}", "Connection: close"]
        raw.sendall("\r\n".join([*lines, *headers, "", ""]).encode("latin-1"))
        return int(raw.makefile("rb").readline().split()[1])


@pytest.mark.parametrize(
    "path",
    ["/open/a", "/open/", "/open-page", "/pages/main.py", "/router/two", "/both",
     "/router/deep/three", "/whole/r", "/sub/opened", "/.well-known/thing", "/health",
     "/started", "/ready", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"],
)  # fmt: skip
def test_what_says_so_is_open(everything, path):
    http, _, _ = everything
    for headers in ({}, {"authorization": "Bearer wrong"}, SENT):
        for method in ("GET", "HEAD"):
            answer = http.request(method, path, headers=headers)
            allowed = {200, 405} if path in _NO_HEAD and method == "HEAD" else {200}
            assert answer.status_code in allowed, (method, headers)


_NO_HEAD = {"/open-page"}


def test_with_the_token_all_of_it_is_there(everything):
    http, _, _ = everything
    http.headers |= SENT
    for path in ("/me", "/hooked", "/page", "/folder/main.py", "/router/one",
                 "/router/deep/four", "/sub/closed", "/open/secret", "/front/main.py"):  # fmt: skip
        assert http.get(path).status_code == 200, path
    assert http.get("/nowhere").status_code == 404
    assert http.post("/me").status_code == 405
    assert http.get("/me/").status_code == 307
    other = {"host": "other.example.com"}
    assert http.get("/host", headers=other).status_code == 200


def test_another_host_has_routes_of_its_own(everything):
    http, seen, _ = everything
    assert http.get("/host", headers={"host": "other.example.com"}).status_code == 401
    assert seen == []


def test_one_method_that_is_public_opens_no_other(everything):
    http, seen, _ = everything
    assert http.get("/both").status_code == 200
    for method in ("DELETE", "POST", "OPTIONS"):
        assert http.request(method, "/both").status_code == 401
    assert seen == []
    assert http.delete("/both", headers=SENT).status_code == 200


def test_nothing_leads_out_of_the_well_known(everything):
    http, seen, _ = everything
    for path in ("/.well-known/oauth-protected-resource", "/.well-known/x/../../me"):
        assert _raw(http, path) == 404
    assert _raw(http, "/.well-known/../front/main.py") == 404
    assert _raw(http, "/.well-known/../folder/main.py") == 404
    assert seen == []


def test_a_folder_at_the_root_is_closed_under_the_well_known_too(app_of, served):
    app, _ = app_of(
        """
        import pathlib
        @hook(Assembling)
        def more(http: Assembling):
            here = str(pathlib.Path(__file__).parent)
            http.app.mount("/", StaticFiles(directory=here))
        """
    )
    with served(app, "--auth-token", TOKEN) as http:
        for path in ("/main.py", "/.well-known/../main.py", "/.well-known/x"):
            assert _raw(http, path) == 401
            assert _raw(http, path, f"Authorization: Bearer {TOKEN}") in (200, 404)


def test_what_comes_after_the_guard_is_closed_too(everything):
    http, _, app = everything
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    from kubed.http.serving.server import HttpServer

    async def late(request):
        return PlainTextResponse("in")

    its = app.container.built
    server = next(each for each in its.values() if isinstance(each, HttpServer))
    inside = server.edge.app
    inside.router.routes.insert(0, Route("/late", late))
    inside.router._mark_routes_changed()
    assert http.get("/late").status_code == 401
    assert http.get("/late", headers=SENT).text == "in"


def test_a_websocket_is_refused_at_its_handshake(everything):
    http, _, _ = everything
    url = f"ws://127.0.0.1:{http.base_url.port}"
    with connect(f"{url}/heard") as heard:
        assert heard.recv() == "in"
    with connect(f"{url}/live", additional_headers=SENT) as live:
        assert live.recv() == "in"
    for path in ("/live", "/nowhere", "/me", "/heard/x"):
        with pytest.raises(InvalidStatus) as refused:
            connect(f"{url}{path}")
        assert refused.value.response.status_code == 401
        assert refused.value.response.headers["www-authenticate"] == "Bearer"


def test_what_replaces_a_probe_or_the_document_is_closed(app_of, served):
    """It is the app's own, and can say anything."""
    app, _ = app_of(
        """
        @api.get("/ready")
        async def ready(): return "why it isn't"
        @hook(Assembling)
        def more(http: Assembling):
            @http.app.get("/started")
            async def started(): return "since when"
        """
    )
    with served(app, "--auth-token", TOKEN) as http:
        assert http.get("/health").status_code == 200
        assert http.get("/ready").status_code == 401
        assert http.get("/started").status_code == 401


def test_who_is_refused_has_nothing_built_or_read(app_of, served):
    app, module = app_of(
        """
        @provide(lifetime=TRANSIENT)
        class Costly:
            def __init__(self): SEEN.append("built")
        @api.post("/costly")
        async def costly(asked: Request, costly: Costly):
            SEEN.append(len(await asked.body()))
        """
    )
    with served(app, "--auth-token", TOKEN) as http:
        url = http.base_url
        with socket.create_connection((url.host, url.port), 5) as raw:
            lines = "POST /costly HTTP/1.1", f"Host: {url.host}", "Content-Length: 99"
            raw.sendall("\r\n".join([*lines, "", ""]).encode())  # and never the body
            assert b" 401 " in raw.makefile("rb").readline()
        assert module.SEEN == []
        assert http.post("/costly", headers=SENT, content="abc").status_code == 200
    assert module.SEEN == ["built", 3]


def test_an_app_that_somebody_serves_himself_is_closed_too(app_of, monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN", TOKEN)
    app, module = app_of(ME)

    async def ask(container, path, given=None, **options):
        made = module.make_app(container, **options)
        transport = httpx2.ASGITransport(app=made)
        async with httpx2.AsyncClient(transport=transport) as http:
            url = f"http://localhost{path}"
            return (await http.get(url, headers=given)).status_code

    async def asked():
        from starlette.responses import PlainTextResponse
        from starlette.routing import Route

        async def mine(request):
            return PlainTextResponse("in")

        box = app.container
        routes = [Route("/mine", mine)]
        return [
            await ask(box, "/me"),
            await ask(box, "/me", SENT),
            await ask(box, "/hello"),
            await ask(box, "/mine", routes=routes),
            await ask(box, "/docs", routes=routes),
            await ask(box, "/me", {"origin": "https://evil.example.com"}),
        ]

    import asyncio

    app._load_modules()
    assert asyncio.run(asked()) == [401, 200, 200, 401, 200, 401]


async def test_a_container_without_the_module_checks_where_a_page_is_from(app_of):
    _, module = app_of(ME)
    transport = httpx2.ASGITransport(app=module.make_app(Container()))
    async with httpx2.AsyncClient(transport=transport) as http:
        evil = {"origin": "https://evil.example.com"}
        assert (await http.get("http://acme/me")).status_code == 200
        assert (await http.get("http://acme/me", headers=evil)).status_code == 403


# --- Who may --------------------------------------------------------------------------

ROLES = """
from kubed.http.auth import SignIn
from starlette.exceptions import HTTPException

@provide(symbol=SignIn)
class ByName(SignIn):
    kinds = ("by name",)
    async def who(self, asked):
        kind, _, rest = asked.headers.get("x-who", "").partition(":")
        if kind == "raise": raise {"bug": ValueError("hunter2"), "down": Unavailable("later"),
            "http": HTTPException(429, "slowly", {"Retry-After": "9"}), "denied": Denied("not you")}[rest]
        if kind == "text": return rest
        if kind == "nobody": return Principal("nobody", "x", admin=True)
        return Principal("name", kind, roles=rest.split(",")) if kind else None

@api.get("/editors/{n}")
@requires("editor", "writer")
async def editors(n: int): SEEN.append("editors"); return "in"
@api.get("/admins")
@requires(admin=True)
async def admins(): SEEN.append("admins"); return "in"
@api.get("/hello")
@public
async def hello(who: Principal): return who.subject
@api.get("/me")
async def me(who: Principal): return who.subject

async def plain(request): SEEN.append("plain"); return PlainTextResponse("in")
router = APIRouter()
@router.get("/one")
@requires("editor")
async def one(): SEEN.append("one")

class Odd(APIRouter):
    def matches(self, scope):
        from starlette.routing import Match
        its = scope["path"].startswith("/odd")
        return (Match.FULL if its else Match.NONE), {}

@hook(Assembling)
def more(http: Assembling):
    app = http.app
    app.add_route("/hooked", requires("editor")(plain))
    app.include_router(router, prefix="/router")
    app.include_router(requires("editor")(APIRouter(routes=[])) , prefix="/none")
    sub = FastAPI()
    sub.add_api_route("/closed", requires("editor")(lambda: SEEN.append("sub")))
    sub.add_api_route("/opened", public(lambda: SEEN.append("sub")))
    sub.add_api_route("/any", lambda: "in")
    app.mount("/sub", sub)
    app.mount("/admin", requires(admin=True)(FastAPI(routes=sub.router.routes)))
    odd = Odd(prefix="")
    odd.add_api_route("/odd/x", lambda: "in")
    app.include_router(odd)
"""


@pytest.fixture
def roles(app_of, served):
    app, module = app_of(ROLES)
    with served(app) as http:
        yield http, module.SEEN


@pytest.mark.parametrize(
    "path",
    ["/editors/1", "/hooked", "/router/one", "/sub/closed", "/admins", "/admin/any",
     "/admin/opened", "/admin/closed"],
)  # fmt: skip
def test_a_role_is_needed_wherever_the_mark_is(roles, path):
    http, seen = roles
    for method in ("GET", "HEAD"):  # which FastAPI answers by what answers GET
        answer = http.request(method, path, headers={"x-who": "ann:reader,other"})
        assert answer.status_code == 403, method
    answer = http.get(path, headers={"x-who": "ann:reader"}).json()
    assert answer["code"] == "denied"
    assert "admin" in answer["detail"] or "editor" in answer["detail"]
    assert http.get(path).status_code == 401
    assert seen == []
    if "admin" not in path:
        assert http.get(path, headers={"x-who": "bob:editor"}).status_code == 200


def test_a_role_goes_before_what_was_sent_is_read(roles):
    http, _ = roles
    assert http.get("/editors/x", headers={"x-who": "ann:reader"}).status_code == 403
    assert http.get("/editors/x", headers={"x-who": "bob:writer"}).status_code == 422
    assert http.get("/sub/any", headers={"x-who": "ann:reader"}).status_code == 200


def test_a_router_that_chooses_by_itself_is_for_an_admin(roles):
    http, _ = roles
    assert http.get("/odd/x").status_code == 401
    assert http.get("/odd/x", headers={"x-who": "ann:editor"}).status_code == 403


def test_an_error_in_it_lets_nobody_in(roles, said, caplog):
    http, seen = roles
    for who, status in {"raise:bug": 500, "raise:down": 503, "raise:http": 429,
                        "raise:denied": 403, "text:ann": 500, "nobody:": 401}.items():  # fmt: skip
        answer = http.get("/admins", headers={"x-who": who})
        assert answer.status_code == status, who
        assert "hunter2" not in answer.text and "ValueError" not in answer.text
        assert http.get("/hello", headers={"x-who": who}).json() == "nobody"
        assert http.get("/health", headers={"x-who": who}).status_code == 200
    assert (
        http.get("/me", headers={"x-who": "raise:http"}).headers["retry-after"] == "9"
    )
    assert seen == []
    bugs = [
        e
        for e in caplog.records
        if e.exc_info and "was answered with 500" in e.getMessage()
    ]
    assert [each.getMessage() for each in bugs] == [
        "GET /admins was answered with 500"
    ] * 2


# --- What is said ---------------------------------------------------------------------


def test_a_refusal_never_says_why(closed):
    answer = closed.get("/me")
    assert answer.json() == {
        "title": "Unauthorized",
        "status": 401,
        "detail": "sign in first",
        "code": "not_signed_in",
    }
    assert answer.headers["www-authenticate"] == "Bearer"
    assert answer.headers["content-type"] == "application/problem+json"
    for sent in ("Bearer wrong", "bearer wrong", "BEARER a b"):
        wrong = closed.get("/me", headers={"authorization": sent})
        assert wrong.json() == answer.json()
        assert wrong.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    basic = closed.get("/me", headers={"authorization": "Basic YTpi"})
    assert basic.headers["www-authenticate"] == "Bearer"


def test_the_log_says_why_and_who_and_no_token(app_of, served, said, caplog):
    app, _ = app_of(ME)
    levels = "kubed.http=debug,kubed.http.requests=info,uvicorn=debug"
    with served(app, "--auth-token", TOKEN, "--log-levels", levels) as http:
        http.get("/me")
        nothing_sent = len(said("refused"))
        http.get("/me", headers={"authorization": "Bearer made-up-by-somebody"})
        http.get("/me", headers=SENT)
        http.get("/made-up-by-somebody")
    assert nothing_sent == 0
    assert said("refused") == ["a token was refused: it isn't the app's"]
    lines = [each for each in caplog.records if each.name == "kubed.http.requests"]
    assert [(each.getMessage(), each.who) for each in lines] == [
        ("GET /me 401", "nobody"),
        ("GET /me 401", "nobody"),
        ("GET /me 200", "admin"),
        ("GET (no route) 401", "nobody"),
    ]
    every = [f"{each.getMessage()} {vars(each)}" for each in caplog.records]
    ours = [each for each in every if "httpx2" not in each]
    assert not [each for each in ours if TOKEN in each or "made-up" in each]


def test_a_page_that_is_let_in_can_read_a_401(app_of, served):
    app, _ = app_of(ME)
    page = {"origin": "https://app.example.com"}
    asks = {"access-control-request-method": "GET"}
    asks["access-control-request-headers"] = "authorization"
    words = "--auth-token", TOKEN, "--allowed-origins", page["origin"]
    with served(app, *words) as http:
        assert http.options("/me", headers=page | asks).status_code == 200
        for path, status in (("/me", 401), ("/hello", 200)):
            answer = http.get(path, headers=page)
            assert answer.status_code == status
            assert answer.headers["access-control-allow-origin"] == page["origin"]
        assert http.get("/me", headers=page | SENT).status_code == 200
        # Once it is checked who asks, where a page is from is no matter.
        other = {"origin": "https://evil.example.com"}
        assert http.get("/me", headers=other | SENT).status_code == 200
        assert http.get("/me", headers=other).status_code == 401


def test_the_apps_own_cors_answers_before_it_too(app_of, served):
    app, _ = app_of(
        ME
        + """
from starlette.middleware.cors import CORSMiddleware
@hook(Assembling)
def cors(http: Assembling):
    http.app.add_middleware(CORSMiddleware, allow_origins=["https://app.example.com"])
"""
    )
    page = {"origin": "https://app.example.com"}
    with served(app, "--auth-token", TOKEN) as http:
        answer = http.get("/me", headers=page)
        assert answer.status_code == 401
        assert answer.headers["access-control-allow-origin"] == page["origin"]


# --- The keys, and what it costs ------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "cls", "settings"),
    [("auth", AuthSettings, AUTH), ("oidc", OidcSettings, OIDC)],
)
def test_the_settings_are_those_of_the_class(name, cls, settings):
    its = Key(name, cls).settings
    shown = [
        (each.path, each.env, each.arg, each.doc, each.default, each.kind)
        for each in settings
    ]
    assert shown == [(s.path, s.env, s.arg, s.doc, s.default, s.kind) for s in its]
    secret = {each.path for each in its if "Secret" in str(each.type)}
    assert secret == (
        {"auth.token", "auth.previous_token"} if name == "auth" else set()
    )
    for mine, other in zip(settings, its, strict=True):
        if mine.path not in secret:
            assert mine.type == other.type


def test_a_key_of_the_apps_own_called_auth_is_an_error(app_of, starts):
    app, _ = app_of(
        ME
        + """
@config("auth")
class Mine(Config):
    users: int = 1
"""
    )
    with pytest.raises(Miswired, match="give the key another name"):
        starts(app)


def test_the_log_never_has_a_token_of_the_config_by_its_repr():
    made = AuthSettings(token=TOKEN, previous_token=OLD)
    assert TOKEN not in repr(made) and OLD not in repr(made)


@pytest.mark.parametrize("env", [{}, {"AUTH_TOKEN": TOKEN}])
def test_what_a_command_and_an_app_with_a_token_load(tmp_path, env):
    (tmp_path / "small.py").write_text(
        "import sys\n"
        "from kubed.core import App, Principal, command\n"
        "from kubed.http import api\n"
        "@command\n"
        "def idle(who: Principal) -> None: show()\n"
        "@api.get('/me')\n"
        "async def me(who: Principal, run: App) -> str: show(); run.stop(); return 'x'\n"
        "def show(): print([m for m in ('pydantic', 'jwt', 'fastmcp', 'starlette')"
        " if m in sys.modules])\n"
        "sys.exit(App('small', version='1', autoload=False).run(*sys.argv[1:]))\n"
    )
    found = subprocess.run(
        [sys.executable, tmp_path / "small.py", "idle"],
        capture_output=True,
        text=True,
        env={"PATH": "", **env},
    )
    assert found.stdout == "[]\n", found.stderr
