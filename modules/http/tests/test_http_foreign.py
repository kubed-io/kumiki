"""While nobody is checked, a page from elsewhere may not ask (SIGN-44, SIGN-45)."""

from __future__ import annotations

import httpx2
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from kubed.core import App
from kubed.core.errors import Misconfigured
from kubed.http.serving.foreign import Foreign, is_local, origin_of
from kubed.http.serving.settings import HttpSettings

pytestmark = pytest.mark.unit


def read(environ):
    """The setting as an app has it that is started with these env vars."""
    with pytest.MonkeyPatch.context() as patch:
        for name, value in environ.items():
            patch.setenv(name, value)
        app = App("x", autoload=False, args=[])
        app.load("http")
        return app.config[HttpSettings]


ONE = """
@api.post("/wipe")
async def wipe() -> str:
    SEEN.append(1)
    return "wiped"

@hook("http:assembling")
def more(http: Assembling):
    async def live(ws: WebSocket):
        await ws.accept()
        await ws.send_text("hi")
        await ws.close()
    http.app.add_api_websocket_route("/live", live)
"""
EVIL = "https://evil.example.com"


def _status(http, **headers):
    return http.post("/wipe", headers=headers).status_code


def test_a_page_from_elsewhere_may_not_ask(app_of, served, said):
    app, module = app_of(ONE)
    with served(app) as http:
        port = http.base_url.port
        assert _status(http) == 200  # a program sends no Origin
        assert _status(http, origin=f"http://127.0.0.1:{port}") == 200
        assert _status(http, origin="http://localhost:5173") == 200  # as at /mcp
        module.SEEN.clear()
        for origin in (EVIL, "null", "", "file://", "http://[", "http://localhost.evil.example.com"):  # fmt: skip
            assert _status(http, origin=origin) == 403, origin
        two = [("origin", f"http://127.0.0.1:{port}"), ("origin", EVIL)]
        assert http.post("/wipe", headers=two).status_code == 403
        answer = http.post("/nowhere", headers={"origin": EVIL})
        assert answer.headers["content-type"] == "application/problem+json"
        assert answer.status_code == 403
    assert module.SEEN == []
    (line,) = [each for each in said("is foreign") if "origin" in each]
    assert "ALLOWED_ORIGINS" in line
    assert "evil" not in line


def test_a_name_that_was_made_to_lead_here_is_no_way_in(app_of, served):
    app, module = app_of(ONE)
    with served(app) as http:
        port = http.base_url.port
        for host in ("localhost", f"localhost:{port}", "[::1]:80", "127.0.0.2"):
            assert _status(http, host=host) == 200, host
        module.SEEN.clear()
        # Both are its own, so the page and the host are the same.
        evil = {"host": f"evil.example.com:{port}"}
        evil["origin"] = f"http://evil.example.com:{port}"
        for host in (evil, {"host": "evil.example.com"}, {"host": ""}):
            assert _status(http, **host) == 421
    assert module.SEEN == []


def test_the_names_that_it_is_known_by(app_of, served, monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "false")  # a public address is meant
    app, _ = app_of(ONE)
    words = "--public-url=https://api.example.com", "--allowed-hosts=*.tools.svc"
    with served(app, *words) as http:
        assert _status(http, host="api.example.com") == 200
        assert _status(http, host="weather.tools.svc:8080") == 200
        assert _status(http, host="tools.svc") == 421
        # What speaks TLS for it may send another host on.
        assert _status(http, origin="https://api.example.com") == 200


def test_on_every_address_any_host_is_taken_and_a_page_still_is_not(app_of, served):
    app, _ = app_of(ONE)
    with served(app, "--host", "0.0.0.0") as http:
        assert _status(http, host="weather") == 200
        assert _status(http, host="weather", origin="http://weather") == 200
        assert _status(http, host="weather", origin="https://weather") == 200
        assert _status(http, host="weather:80", origin="http://weather") == 200
        assert _status(http, host="weather", origin="http://weather:81") == 403
        assert _status(http, host="weather", origin=EVIL) == 403


def test_pages_that_may(app_of, served):
    app, _ = app_of(ONE)
    asks = {"access-control-request-method": "POST"}
    asks["access-control-request-headers"] = "authorization,mcp-protocol-version"
    with served(app, "--allowed-origins", "https://app.example.com/") as http:
        ours = {"origin": "https://app.example.com"}
        answer = http.post("/wipe", headers=ours)
        assert answer.status_code == 200
        assert answer.headers["access-control-allow-origin"] == ours["origin"]
        answer = http.options("/wipe", headers=ours | asks)
        assert answer.status_code == 200
        assert "authorization" in answer.headers["access-control-allow-headers"]
        assert "access-control-allow-credentials" not in answer.headers
        assert _status(http, origin=EVIL) == 403
        answer = http.options("/wipe", headers={"origin": EVIL} | asks)
        assert "access-control-allow-origin" not in answer.headers


def test_a_websocket_is_refused_at_its_handshake(app_of, served):
    app, _ = app_of(ONE)
    with served(app) as http:
        url = f"ws://127.0.0.1:{http.base_url.port}/live"
        with connect(url) as socket:
            assert socket.recv() == "hi"
        with pytest.raises(InvalidStatus) as refused:
            connect(url, origin=EVIL)
        assert refused.value.response.status_code == 403


async def test_by_the_connection_where_nobody_says_what_it_listens_on():
    async def inside(scope, receive, send):
        from starlette.responses import Response

        await Response("in")(scope, receive, send)

    for at, status in (("127.0.0.1", 421), ("10.0.0.7", 200)):
        transport = httpx2.ASGITransport(app=_from(at, Foreign(inside)))
        async with httpx2.AsyncClient(transport=transport) as http:
            assert (await http.get("http://weather")).status_code == status
            assert (await http.get("http://localhost")).status_code == 200


def _from(address, app):
    async def served(scope, receive, send):
        await app({**scope, "server": (address, 80)}, receive, send)

    return served


@pytest.mark.parametrize(
    "given", ["app.example.com", "https://app.example.com/x", "https://a@b.example.com", "https://*.example.com/", "null", "ftp://a.example.com", "https://a.example.com:x"]
)  # fmt: skip
def test_what_is_no_origin_is_refused(given):
    with pytest.raises(Misconfigured, match="allowed_origins"):
        read({"ALLOWED_ORIGINS": given})


def test_origins_as_a_browser_writes_them():
    given = {"ALLOWED_ORIGINS": "HTTPS://App.example.com:443/, http://[::1]:80,*"}
    found = read(given)
    assert found.allowed_origins == ["https://app.example.com", "http://[::1]", "*"]
    assert origin_of("http://a.example.com:443") == "http://a.example.com:443"
    local = ("localhost", "LOCALHOST:80", "127.9.9.9", "[::1]:8000", "::1")
    assert all(map(is_local, local))
    others = ("", "0.0.0.0", "::", "localhost.example.com", "127.0.0.1.example.com")
    assert not any(map(is_local, others))
