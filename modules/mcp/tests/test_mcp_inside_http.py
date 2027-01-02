"""MCP as a path of the app's HTTP server, over a real port."""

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
from fastmcp import Client

from kubed.core import App, KubedError, KubedModule
from kubed.http.module import HttpModule
from kubed.mcp.module import McpModule

pytestmark = pytest.mark.unit

HEAD = """
from fastmcp.server.middleware import Middleware
from kubed import mcp
from kubed.core import *
from kubed.core import App, KubedError
from kubed.http import api
from kubed.mcp import McpMiddleware
from kubed.server import Server
SEEN = []
"""
TOOL = """
class Forecasts:
    def of(self, region):
        if region == "south": raise NotFound("no forecast for south")
        return "rain"
@api.get("/forecasts/{region}")
@mcp.tool
async def forecast(region: str, forecasts: Forecasts) -> str:
    return forecasts.of(region)
"""


@pytest.fixture
def make(written):
    """Both modules are imported above, or ``written`` would forget them."""
    assert issubclass(HttpModule, KubedModule) and issubclass(McpModule, KubedModule)

    def made(source, name="acme", **given):
        file = f"{name}_app.main"
        module = written.load(file, HEAD + textwrap.dedent(source))
        return App(name, file=file, version="1.2.3", **given), module

    return made


@pytest.fixture
def serving(caplog):
    @contextmanager
    def run(app, *words):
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


def ask(url, what):
    """What ``what`` gives of a client of the server at ``url``."""

    async def asking():
        async with Client(f"{url}/mcp") as client:
            return await what(client)

    return asyncio.run(asking())


async def _names(client):
    return sorted(each.name for each in await client.list_tools())


def _post(url, method="tools/list", **headers):
    about = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "x", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    listens = {"notifications": {"toolsListChanged": True}}
    return httpx2.Request(
        "POST",
        f"{url}/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": {"_meta": about, **listens},
        },
        headers={
            "accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2026-07-28",
            "mcp-method": method,
            **headers,
        },
    )


def _status(url, **headers):
    with httpx2.Client() as http:
        return http.send(_post(url, **headers)).status_code


def test_one_function_is_answered_at_both_doors(make, serving, caplog):
    app, _ = make(TOOL)

    async def what(client):
        good = await client.call_tool("forecast", {"region": "north"})
        bad = await client.call_tool(
            "forecast", {"region": "south"}, raise_on_error=False
        )
        return good.data, bad.content[0].text

    with serving(app, "--log-levels", "kubed.http.requests=info") as url:
        assert ask(url, what) == ("rain", "no forecast for south")
        assert httpx2.get(f"{url}/forecasts/north").json() == "rain"
        assert "/mcp" not in httpx2.get(f"{url}/openapi.json").json()["paths"]
    assert _said(caplog, "POST /mcp 200")
    assert not _said(caplog, "session manager")


def test_it_is_enough_without_an_endpoint(make, serving):
    app, _ = make("@mcp.tool\nasync def hi() -> str: return 'hi'")
    with serving(app) as url:
        assert ask(url, _names) == ["hi"]
    with serving(app) as url:  # and again, in the same process
        assert ask(url, _names) == ["hi"]


def test_a_host_name_is_answered_when_it_is_the_apps(make, serving):
    app, _ = make(TOOL)
    public = {"host": "weather.example.com"}
    page = {**public, "origin": "https://weather.example.com"}
    with serving(app) as url:
        assert (_status(url), _status(url, **public)) == (200, 421)
    public_url = "--public-url", "https://weather.example.com/", "--no-auth-enabled"
    with serving(again(app), *public_url) as url:
        assert (_status(url), _status(url, **public), _status(url, **page)) == (
            *(200, 200, 200),
        )
        assert _status(url, **{**page, "origin": "https://evil.example.com"}) == 403
        assert _status(url, host="other.example.com") == 421
    with serving(again(app)) as url:  # nothing of it is left in the process
        assert _status(url, **public) == 421


def test_the_names_that_others_in_a_cluster_ask_by(make, serving):
    app, _ = make(TOOL)
    words = "--allowed-hosts", "flows,*.tools.svc"
    both = *words, "--public-url", "https://weather.example.com", "--no-auth-enabled"
    asked = ("flows:8000", "flows.tools.svc", "weather.example.com", "other")
    for given, said in ((words, (200, 200, 421, 421)), (both, (200, 200, 200, 421))):
        with serving(again(app), *given) as url:
            assert tuple(_status(url, host=each) for each in asked) == said


def test_a_stream_that_is_listened_on_ends_when_it_stops(make, serving, caplog):
    app, _ = make(TOOL)
    for _ in range(2):  # the second run has a stop of its own
        with serving(app) as url, httpx2.Client(timeout=20) as http:
            got = http.send(_post(url, "subscriptions/listen"), stream=True)
            parts = got.iter_text()
            first = next(parts)
            at = time.monotonic()
            stop(app)
            assert "acknowledged" in first + "".join(parts)
            assert time.monotonic() - at < 2
        assert not [each for each in caplog.records if each.levelname == "ERROR"]


@pytest.mark.parametrize(
    "path", ["@api.get('/{rest:path}')", "@api.post('/{rest:path}')"]
)
def test_an_endpoint_that_takes_the_rest_leaves_it_alone(make, serving, path):
    app, _ = make(TOOL + path + "\nasync def rest(rest: str): return 'rest'")
    with serving(app) as url:
        assert ask(url, _names) == ["forecast"]
        method = "POST" if "post" in path else "GET"
        assert httpx2.request(method, f"{url}/a/b").json() == "rest"


def test_an_endpoint_at_its_path_is_an_error(make):
    app, _ = make(TOOL + "@api.post('/mcp')\nasync def mine(): ...")
    with pytest.raises(KubedError, match="MCP is served at /mcp"):
        app.run("serve", "--port", "0")


# --- What a server has beside its tools -----------------------------------------------

AROUND = """
class Around(Middleware):
    async def on_call_tool(self, context, call_next):
        SEEN.append(type(self).__name__)
        return await call_next(context)
"""
MODULE = f"""
from fastmcp.server.middleware import Middleware
from kubed import mcp
from kubed.core import KubedModule, hook
SEEN = []
{AROUND}
@mcp.middleware
class Theirs(Around): ...
@mcp.middleware
class Gone(Around): ...
@mcp.instructions
def about() -> str: return "The module's."
class Plug(KubedModule):
    @hook("mcp:assembling")
    def more(self, it: mcp.Assembling):
        it.server.tool(lambda: "hi", name="plugs")
"""


def test_middlewares_instructions_and_the_moment(make, serving, written):
    plug = written.load("plug.module", MODULE)
    app, module = make(
        f"""
        import plug.module
        SEEN = plug.module.SEEN
        {textwrap.indent(AROUND, " " * 8).strip()}
        class Hub: name = "hub"
        setting("limit", int, default=3)
        remove(McpMiddleware, "Gone")
        @mcp.middleware
        class First(Around):
            def __init__(self, hub: Hub, limit: Setting[int]):
                SEEN.append((hub.name, limit))
        @mcp.middleware
        class Second(Around): ...
        @mcp.middleware
        class Refuses(Middleware):
            async def on_call_tool(self, context, call_next):
                if context.message.name == "no": raise Denied("you may not")
                return await call_next(context)
        @mcp.tool
        async def no() -> str: return ""
        @mcp.instructions
        async def about(limit: Setting[int]) -> str: return f"At most {{limit}}."
        @hook("mcp:assembling")
        def last(it: mcp.Assembling):
            SEEN.append(it.server.instructions)
            it.server.instructions += " Ask."
        """
    )
    app.load(plug.Plug)

    async def what(client):
        refused = await client.call_tool("no", raise_on_error=False)
        said = (await client.call_tool("plugs")).content[0].text
        return refused.content[0].text, said, client.instructions

    with serving(app, "--limit", "4") as url:
        before, module.SEEN[:] = module.SEEN[:], []
        told = ask(url, what)
    assert before == [("hub", 4), "At most 4."]
    assert told == ("you may not", "hi", "At most 4. Ask.")
    assert module.SEEN == ["First", "Second", "First", "Second", "Theirs"]


def test_what_a_middleware_needs_lives_as_long_as_the_server(make):
    app, _ = make(
        """
        class Call: ...
        @provide(lifetime=TRANSIENT)
        def call() -> Call: return Call()
        @mcp.middleware
        class Wrong(Middleware):
            def __init__(self, call: Call): ...
        @mcp.tool
        async def hi() -> str: return ""
        """
    )
    with pytest.raises(KubedError, match=r"singleton and cannot depend on Call"):
        app.run("serve", "--port", "0")


def test_a_decorator_says_what_it_takes():
    from kubed import mcp

    with pytest.raises(TypeError, match="@middleware takes a class"):
        mcp.middleware(lambda: 1)  # type: ignore[type-var]
    with pytest.raises(TypeError, match="@instructions takes a function"):
        mcp.instructions(int)


# --- Which server ---------------------------------------------------------------------


def test_who_puts_nothing_in_opens_no_port(make, written):
    """Such as a module that has something for every MCP server."""
    written.load(
        "watch.module",
        """
        from kubed import mcp
        from kubed.core import KubedModule, hook
        class Watch(KubedModule):
            @hook("mcp:assembling")
            def watch(self, it: mcp.Assembling): ...
        """,
    )
    app, module = make(
        "from watch.module import Watch\n@mcp.middleware\nclass M(Middleware): ..."
    )
    app.load(module.Watch)
    with pytest.raises(KubedError, match="serve needs a Server, and there is none"):
        app.run("serve", "--port", "0")


SERVER = """
class Mine(Server):
    async def start(self): SEEN.append("mine")
    async def stop(self): ...
    async def ended(self): ...
@provide(symbol=Annotated[Server, Label("mine")])
def mine() -> Server: return Mine()
"""


def test_an_app_says_which_of_several_servers(make, serving):
    app, module = make("from typing import Annotated" + SERVER + TOOL)
    with pytest.raises(KubedError, match="Server alone could be any of several"):
        app.run("serve", "--port", "0")
    app.container.set_default(module.Server, "mine")
    assert app.run("serve", "--port", "0") == 0
    assert module.SEEN == ["mine"]


@pytest.mark.parametrize("words", ["'idle'", "'--help'"])
def test_a_command_that_does_not_serve_loads_none_of_it(words):
    code = f"""
import sys
from kubed.core import App, command, hook
from kubed import mcp
@mcp.tool
def x(): ...
@mcp.middleware
class Counts: ...
@mcp.instructions
def about() -> str: ...
@hook("mcp:assembling")
def more(it: mcp.Assembling): ...
@command
def idle(): ...
app = App("a", version="1")
app.run({words})
assert "mcp" in app.modules.installed
heavy = {{"fastapi", "fastmcp", "mcp", "uvicorn", "pydantic", "anyio"}}
assert not heavy & set(sys.modules), heavy & set(sys.modules)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
