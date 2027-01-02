"""One sign-in for the API and for MCP, over a real port (SIGN-2, 8, 28, 29, 34, 36)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import contextmanager

import httpx2
import pytest
from app_ends import again, stop
from fastmcp import Client, FastMCP

from kubed.core import App, KubedModule, Principal, acting_as
from kubed.core.errors import Miswired
from kubed.core.principal import WHO
from kubed.http.module import HttpModule
from kubed.mcp.module import McpModule
from kubed.mcp.tools.server import put_in

pytestmark = pytest.mark.unit

TOKEN = "0123456789abcdef0123456789abcdef"

HEAD = """
from __future__ import annotations
import asyncio
from fastmcp.server.dependencies import get_access_token
from kubed import mcp
from kubed.core import *
from kubed.core import App, KubedError
from kubed.http import Assembling, api
from kubed.http.auth import SignIn
SEEN = []
"""
BOTH = """
class Costly:
    def __init__(self): SEEN.append("built")
@api.get("/me")
@mcp.tool
@mcp.prompt
@mcp.resource("who://me")
async def me(who: Principal) -> str:
    return f"{who.kind} {who.subject}"
@mcp.resource("who://{n}/me")
def of(n: str, who: Principal) -> str: return f"{who.kind} {who.subject}"
@api.delete("/forecasts/{region}")
@mcp.tool
@requires("editor")
async def forget(region: str, who: Principal, costly: Costly) -> str:
    return f"{who.subject} forgot {region}"
@mcp.prompt
@requires("editor")
def closed_prompt() -> str: return "in"
@requires("editor")
@mcp.resource("closed://it")
def closed_resource() -> str: return "in"
@mcp.resource("closed://{n}")
@requires("editor")
def closed_template(n: str) -> str: return "in"
@mcp.tool
@requires(admin=True)
def wipe() -> str: return "wiped"
@api.get("/hello")
@public
@mcp.tool
async def hello(who: Principal) -> str: return who.subject
@mcp.tool
async def slow(who: Principal, box: Container) -> list[str]:
    await asyncio.sleep(0.01)
    its = get_access_token()
    return [who.subject, (await box.get(Principal)).subject, its.subject, its.token]
"""
NAMES = """
@provide(symbol=SignIn)
class ByName(SignIn):
    kinds = ("by name",)
    async def who(self, asked):
        name, _, roles = asked.headers.get("x-who", "").partition(":")
        if name == "bug": raise ValueError("hunter2")
        if name == "down": raise Unavailable("later")
        return Principal("name", name, roles=roles.split(",")) if name else None
"""


@pytest.fixture
def make(written, monkeypatch):
    """Both modules are imported above, or ``written`` would forget them."""
    assert issubclass(HttpModule, KubedModule) and issubclass(McpModule, KubedModule)
    for name in ("AUTH_ENABLED", "AUTH_TOKEN", "OIDC_ISSUER"):
        monkeypatch.delenv(name, raising=False)

    def made(source, name="acme"):
        file = f"{name}_app.main"
        module = written.load(file, HEAD + textwrap.dedent(source))
        return App(name, file=file, version="1.2.3"), module

    return made


@pytest.fixture
def serving(caplog):
    @contextmanager
    def run(app, *words):
        app = app if app._runner is None else again(app)
        caplog.clear()
        ended = []

        def go():
            try:
                ended.append(app.run("serve", "--port", "0", *words))
            except Exception as error:  # noqa: BLE001 - the test looks at it
                ended.append(error)

        thread = threading.Thread(target=go)
        thread.start()
        try:
            until = time.monotonic() + 20
            while not (said := _said(caplog, "listening on")) and not ended:
                assert time.monotonic() < until
                time.sleep(0.01)
            assert said, ended
            yield said[0].split()[-1]
        finally:
            stop(app)
            thread.join(20)
        assert ended == [0]

    return run


def _said(caplog, text):
    return [m for each in caplog.records if text in (m := each.getMessage())]


def _starts(app):
    """One that ought not to. It is told to stop, or a test that fails would hang."""
    app = app if app._runner is None else again(app)
    later = threading.Timer(5, stop, [app])
    later.start()
    try:
        return app.run("serve", "--port", "0")
    finally:
        later.cancel()


def _client(url, **headers):
    from fastmcp.client.transports import StreamableHttpTransport

    return Client(StreamableHttpTransport(f"{url}/mcp", headers=headers))


def ask(url, what, **headers):
    async def asking():
        async with _client(url, **headers) as client:
            return await what(client)

    return asyncio.run(asking())


async def _all_of_me(client):
    return {
        (await client.call_tool("me")).data,
        (await client.get_prompt("me")).messages[0].content.text,
        (await client.read_resource("who://me"))[0].text,
        (await client.read_resource("who://x/me"))[0].text,
    }


def _post(url, path="/mcp", *headers):
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    given = [("accept", "application/json, text/event-stream"), *headers]
    return httpx2.post(f"{url}{path}", json=body, headers=given)


# --- One token at both doors ----------------------------------------------------------


def test_the_token_is_the_admin_at_both_doors(make, serving):
    app, _ = make(BOTH)
    sent = {"authorization": f"Bearer {TOKEN}"}
    with serving(app, "--auth-token", TOKEN) as url:
        assert ask(url, _all_of_me, **sent) == {"token admin"}
        assert httpx2.get(f"{url}/me", headers=sent).json() == "token admin"

        async def forget(client):
            return (await client.call_tool("forget", {"region": "north"})).data

        assert ask(url, forget, **sent) == "admin forgot north"


def test_nobody_gets_in_at_either(make, serving, caplog):
    app, module = make(BOTH)
    bad = [
        [],
        [("authorization", "Bearer wrong")],
        [("authorization", TOKEN)],
        [("authorization", f"Basic {TOKEN}")],
        [("authorization", f"Bearer {TOKEN}"), ("authorization", "Bearer wrong")],
        [("authorization", f"Bearer {TOKEN}"), ("authorization", f"Bearer {TOKEN}")],
        [("x-forwarded-user", "admin"), ("user", "admin")],
    ]
    with serving(app, "--auth-token", TOKEN) as url:
        for headers in bad:
            at_mcp = _post(url, "/mcp", *headers)
            at_api = httpx2.get(f"{url}/me", headers=headers)
            assert (at_mcp.status_code, at_api.status_code) == (401, 401), headers
            for answer in (at_mcp, at_api):
                challenge = answer.headers["www-authenticate"]
                assert challenge.startswith("Bearer")
                sent = any(v[:7] == "Bearer " for _, v in headers)
                assert ("invalid_token" in challenge) is sent
                assert "isn't the app's" not in answer.text
        for method in ("GET", "HEAD", "OPTIONS", "DELETE", "PUT"):
            assert httpx2.request(method, f"{url}/mcp").status_code == 401, method
        for path in ("/mcp/", "//mcp", "/mcp/x", "/MCP", "/mcp%2F", "/x/../mcp"):
            assert _post(url, path).status_code == 401, path
        assert _post(url, "/mcp?access_token=" + TOKEN).status_code == 401
        with pytest.raises(Exception, match="returned an error"):
            ask(url, _all_of_me)
        sent = ("authorization", f"Bearer {TOKEN}")
        assert _post(url, "/mcp/", sent).status_code == 307  # to the one without
        # A client that looks for a page there takes this for no.
        where = f"{url}/.well-known/oauth-protected-resource/mcp"
        assert httpx2.get(where).status_code == 404
    assert module.SEEN == []
    assert not [each for each in caplog.records if TOKEN in each.getMessage()]


def test_with_nothing_set_it_is_the_anonymous_admin(make, serving):
    app, _ = make(BOTH)
    with serving(app) as url:
        assert ask(url, _all_of_me) == {"anonymous anonymous"}
        assert ask(url, _all_of_me, authorization="Bearer x") == {"anonymous anonymous"}


def test_a_page_from_elsewhere_may_not_ask_it_either(make, serving):
    app, _ = make(BOTH)
    evil, ours = ("origin", "https://evil.example.com"), "https://app.example.com"
    with serving(app, "--allowed-origins", ours) as url:
        assert _post(url, "/mcp", evil).status_code == 403
        answer = _post(url, "/mcp", ("origin", ours))
        assert answer.status_code == 200
        assert answer.headers["access-control-allow-origin"] == ours
    with serving(app, "--allowed-origins", ours, "--auth-token", TOKEN) as url:
        sent = ("authorization", f"Bearer {TOKEN}")
        assert _post(url, "/mcp", sent, ("origin", ours)).status_code == 200
        answer = _post(url, "/mcp", ("origin", ours))
        assert answer.status_code == 401
        assert answer.headers["access-control-allow-origin"] == ours


def test_no_token_is_in_the_log_at_any_level(make, serving, caplog):
    app, _ = make(BOTH)
    with serving(app, "--auth-token", TOKEN, "--log-level", "DEBUG") as url:
        for token in (TOKEN, "made-up-by-somebody"):
            _post(url, "/mcp", ("authorization", f"Bearer {token}"))
            httpx2.get(f"{url}/me", headers={"authorization": f"Bearer {token}"})
    ours = [e for e in caplog.records if not e.name.startswith(("httpx", "httpcore"))]
    assert {"kubed.http", "kubed.core"} <= {each.name for each in ours}
    for each in ours:
        text = f"{each.getMessage()} {vars(each)}"
        assert TOKEN not in text and "made-up" not in text, each.name


# --- Who may --------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["ann:reader", "ann:"])
def test_a_role_is_needed_at_both_doors(make, serving, who):
    app, module = make(NAMES + BOTH)

    async def each(client):
        said = []
        for asked in (
            client.call_tool("forget", {"region": "x"}),
            client.get_prompt("closed_prompt"),
            client.read_resource("closed://it"),
            client.read_resource("closed://x"),
            client.call_tool("wipe"),
        ):
            with pytest.raises(Exception, match="this ") as refused:
                await asked
            said.append(str(refused.value))
        return said

    needs = "this needs one of the roles editor"
    with serving(app) as url:
        assert ask(url, _all_of_me, **{"x-who": who}) == {"name ann"}
        *roles, admin = ask(url, each, **{"x-who": who})
        assert all(needs in text for text in roles)
        assert "this is for an admin alone" in admin
        answer = httpx2.delete(f"{url}/forecasts/x", headers={"x-who": who})
        assert (answer.status_code, answer.json()["detail"]) == (403, needs)
        assert module.SEEN == []  # and nothing was built for it

        async def may(client):
            await client.get_prompt("closed_prompt")
            await client.read_resource("closed://it")
            await client.read_resource("closed://x")
            return (await client.call_tool("forget", {"region": "x"})).data

        assert ask(url, may, **{"x-who": "bob:editor"}) == "bob forgot x"


def test_who_came_by_another_header_is_told_to_fastmcp(make, serving):
    app, _ = make(NAMES + BOTH)
    other = {"x-who": "ann:", "authorization": "Basic YTpi"}
    with serving(app) as url:
        assert ask(url, _all_of_me, **other) == {"name ann"}
        assert _post(url, "/mcp", ("x-who", "bug")).status_code == 500
        assert _post(url, "/mcp", ("x-who", "down")).status_code == 503
        assert "hunter2" not in _post(url, "/mcp", ("x-who", "bug")).text


def test_each_of_many_at_once_is_itself(make, serving):
    app, _ = make(NAMES + BOTH)

    async def one(url, number):
        name = f"u-{number % 20}"
        async with _client(url, **{"x-who": f"{name}:"}) as client:
            found = [(await client.call_tool("slow")).data for _ in range(3)]
        return found == [[name, name, name, ""]] * 3

    async def every(url):
        return await asyncio.gather(*(one(url, number) for number in range(40)))

    with serving(app) as url:
        assert all(asyncio.run(every(url)))


# --- The marks ------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["tool", "prompt", "resource('a://b')"])
def test_public_on_what_is_no_endpoint_is_an_error(make, how):
    app, _ = make(f"@mcp.{how}\n@public\ndef it() -> str: return 'x'")
    with pytest.raises(Miswired, match="is @public, and a client signs in"):
        put_in(app.container, FastMCP("x"))
    with pytest.raises(Miswired, match="is @public"):
        _starts(app)


def test_public_on_a_method_that_is_both_is_for_the_endpoint(make, serving):
    app, _ = make(
        """
        @service
        class Desk:
            @api.get("/hello")
            @public
            @mcp.tool
            async def hello(self, who: Principal) -> str: return who.subject
        """
    )
    with serving(app, "--auth-token", TOKEN) as url:
        assert httpx2.get(f"{url}/hello").json() == "nobody"
        assert _post(url).status_code == 401


@pytest.mark.parametrize("mark", ["requires('editor')", "public"])
def test_a_mark_that_fastmcp_wouldnt_hear_is_an_error(make, mark):
    app, _ = make(
        f"""
        @hook("mcp:assembling")
        def more(it: mcp.Assembling):
            @{mark}
            def late() -> str: return "x"
            it.server.tool(late)
        """
    )
    with pytest.raises(Miswired, match="late was given to FastMCP by a hook"):
        _starts(app)


async def test_a_call_that_lost_who_asks_is_nobodys(make):
    """As one that a task makes. It is the anonymous admin only where nobody is
    checked."""
    app, _ = make(BOTH)
    checked = put_in(app.container, FastMCP("x"), checked=True)
    tool = await checked.get_tool("me")
    with pytest.raises(Exception, match="nobody says who asks"):
        await tool.run({})
    with acting_as(Principal("oidc", "ann")):
        assert (await tool.run({})).content[0].text == "oidc ann"
    open_ = put_in(app.container, FastMCP("x"))
    said = (await (await open_.get_tool("me")).run({})).content[0].text
    assert said == "anonymous anonymous"


async def _me(server, **more):
    """What the tool ``me`` says over HTTP, with no guard before it."""
    inside = server.http_app(path="/mcp", stateless_http=True)

    async def served(scope, receive, send):
        await inside({**scope, **more}, receive, send)

    params = {"name": "me", "arguments": {}}
    async with inside.lifespan(inside):
        transport = httpx2.ASGITransport(app=served)
        async with httpx2.AsyncClient(transport=transport) as http:
            answer = await http.post(
                "http://127.0.0.1/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": params,
                },
                headers={"accept": "application/json, text/event-stream"},
            )
    return answer.text


async def test_a_server_of_somebodys_own_is_not_open_either(make, monkeypatch, caplog):
    app, _ = make(BOTH)
    app._load_modules()
    assert "anonymous anonymous" in await _me(put_in(app.container, FastMCP("x")))
    monkeypatch.setenv("AUTH_TOKEN", TOKEN)
    refused = await _me(put_in(again(app).container, FastMCP("x")))
    assert "why is in the server's log" in refused
    assert "anonymous" not in refused
    assert _said(caplog, "the tool me failed")


async def test_it_is_the_request_that_says_who_asks(make):
    """What goes with a task can be of the request that began it."""
    app, _ = make(BOTH)
    server = put_in(app.container, FastMCP("x"), checked=True)
    with acting_as(Principal("oidc", "bob")):
        told = await _me(server, **{WHO: Principal("oidc", "ann")})
    assert "oidc ann" in told


async def test_a_test_in_memory_says_who_asks(make):
    app, _ = make(BOTH)
    server = put_in(app.container, FastMCP("x"))
    with acting_as(Principal("oidc", "ann", roles={"reader"})):
        async with Client(server) as client:
            assert await _all_of_me(client) == {"oidc ann"}
            call = client.call_tool("forget", {"region": "x"}, raise_on_error=False)
            answer = await call
    assert answer.is_error
    assert answer.content[0].text == "this needs one of the roles editor"


# --- On standard input ----------------------------------------------------------------


def test_on_standard_input_nobody_is_checked_and_nothing_is_read(tmp_path):
    (tmp_path / "small.py").write_text(
        "import sys\n"
        "from kubed import mcp\n"
        "from kubed.core import App, Principal, requires\n"
        "@mcp.tool\n"
        "@requires('editor')\n"
        "def me(who: Principal) -> str: return f'{who.kind} {who.admin}'\n"
        "sys.exit(App('small', version='1').run(*sys.argv[1:]))\n"
    )
    from fastmcp.client.transports import StdioTransport

    async def asking():
        words = [str(tmp_path / "small.py"), "serve", "--transport", "stdio"]
        env = {"PATH": "", "AUTH_TOKEN": "short", "OIDC_ISSUER": "nonsense"}
        async with Client(StdioTransport(sys.executable, words, env=env)) as client:
            return (await client.call_tool("me")).data

    assert asyncio.run(asking()) == "anonymous True"


def test_an_api_with_a_token_needs_no_fastmcp(tmp_path):
    (tmp_path / "small.py").write_text(
        "import sys\n"
        "for name in ('fastmcp', 'mcp', 'jwt'): sys.modules[name] = None\n"
        "import asyncio, httpx2\n"
        "from kubed.core import App, Principal\n"
        "from kubed.http import api, make_app\n"
        "@api.get('/me')\n"
        "async def me(who: Principal) -> str: return who.subject\n"
        "app = App('small', version='1', autoload=False)\n"
        "app.load('config')\n"
        "app.load('http')\n"
        "async def main():\n"
        "    transport = httpx2.ASGITransport(app=make_app(app.container))\n"
        "    async with httpx2.AsyncClient(transport=transport) as http:\n"
        "        for sent in ({}, {'authorization': 'Bearer ' + sys.argv[1]}):\n"
        "            print((await http.get('http://x/me', headers=sent)).status_code)\n"
        "asyncio.run(main())\n"
    )
    found = subprocess.run(
        [sys.executable, tmp_path / "small.py", TOKEN],
        capture_output=True,
        text=True,
        env={"PATH": "", "AUTH_TOKEN": TOKEN},
    )
    assert found.stdout == "401\n200\n", found.stderr
