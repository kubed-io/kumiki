"""An app that serves HTTP by ``app.run("serve")``, and one that doesn't."""

from __future__ import annotations

import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import contextmanager

import httpx2
import pytest
from app_ends import again, stop

from kubed.config import Key
from kubed.core import App, KubedError, KubedModule, Server, Unavailable
from kubed.http.module import HttpModule
from kubed.http.serving.section import HttpSettings
from kubed.http.serving.settings import SETTINGS

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, sys
from fastapi import WebSocket
from starlette.responses import StreamingResponse
from kubed.core import *
from kubed.core import App, KubedError
from kubed.http import Assembling, Endpoint, api
SEEN = []
"""


@pytest.fixture
def make(written):
    """An app with ``source`` in its file. It loads HttpModule by itself, which is
    imported above, or ``written`` would forget it after the first test."""
    assert issubclass(HttpModule, KubedModule)

    def made(source, name="acme", **given):
        file = f"{name}_app.main"
        module = written.load(file, HEAD + textwrap.dedent(source))
        return App(name, file=file, version="1.2.3", **given), module

    return made


@pytest.fixture
def serving(caplog):
    @contextmanager
    def run(app, *words, code=0):
        """A client of ``app`` while it serves. In a thread, it has no signals."""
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
            with httpx2.Client(base_url=said[0].split()[-1]) as http:
                yield http
        finally:
            stop(app)
            thread.join(20)
        assert ended == [code]

    return run


def _said(caplog, text):
    return [m for each in caplog.records if text in (m := each.getMessage())]


# --- It serves ------------------------------------------------------------------------


def test_one_endpoint_is_enough(make, serving, caplog):
    app, _ = make(
        "@api.get('/hi/{name}')\nasync def hi(name: str): return f'hi {name}'"
    )
    with serving(app) as http:
        assert http.get("/hi/bob").json() == "hi bob"
        about = http.get("/openapi.json").json()["info"]
    assert about == {"title": "acme", "version": "1.2.3"}
    with serving(app) as http:  # and again, with a new server
        assert http.get("/hi/eve").json() == "hi eve"
    with serving(again(app), "--no-openapi") as http:
        assert http.get("/hi/eve").json() == "hi eve"
        assert http.get("/openapi.json").status_code == 404


def test_workers_alone_open_no_port(make, caplog, monkeypatch):
    monkeypatch.setenv("PORT", "nonsense")  # which nobody reads
    app, module = make(
        """
        @worker(every=0.01)
        async def go(run: Run):
            SEEN.append(1)
            run.stop()
        @command
        async def work(workers: Workers): await workers.run()
        """
    )
    assert app.run("work") == 0
    assert module.SEEN
    assert not _said(caplog, "listening")


def test_an_app_with_nothing_has_nothing_to_serve(make):
    app, _ = make("")
    with pytest.raises(KubedError, match="nothing to serve"):
        app.run("serve")


def test_a_hook_that_puts_nothing_in_opens_no_port_either(make):
    app, module = make("@hook(Assembling)\ndef watch(): SEEN.append(1)")
    with pytest.raises(KubedError, match="nothing to serve"):
        app.run("serve")
    assert module.SEEN == [1]


def test_a_page_that_a_hook_puts_in_is_enough(make, serving, tmp_path):
    (tmp_path / "index.html").write_text("hello")
    app, _ = make(
        f"""
        @hook(Assembling)
        def put_in(http: Assembling): http.app.frontend("/", directory={str(tmp_path)!r})
        """
    )
    with serving(app) as http:
        assert http.get("/").text == "hello"


def test_an_apps_own_server_goes_before_it(make):
    app, module = make(
        """
        @api.get("/x")
        async def x(): ...
        @provide(symbol=Server)
        class Mine(Server):
            async def serve(self): SEEN.append("mine")
            async def stop(self): ...
        """
    )
    assert app.run("serve") == 0
    assert module.SEEN == ["mine"]
    assert app.container.names(Server) == ["http"]


def test_the_settings_are_those_of_the_class():
    its = [each._replace(doc=None) for each in Key("server", HttpSettings).settings]
    assert [each._replace(doc=None)._asdict() for each in SETTINGS] == [
        each._asdict() for each in its
    ]


@pytest.mark.parametrize(
    ("words", "said"),
    [
        (["--host", "nowhere.invalid"], "can't listen on nowhere.invalid:8000"),
        (["--port", "99999"], "can't listen on 127.0.0.1:99999"),
        (["--port", "x"], "server.port"),
    ],
)
def test_an_address_that_cant_be_had_is_told_before_it_starts(
    make, words, said, caplog
):
    app, _ = make("@api.get('/x')\nasync def x(): ...")
    with pytest.raises(KubedError, match=said) as failed:
        app.run("serve", *words)
    assert app.report(failed.value) == 2
    assert not _said(caplog, "has started")


def test_a_port_that_is_taken(make):
    app, _ = make("@api.get('/x')\nasync def x(): ...")
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(KubedError, match="can't listen"):
            app.run("serve", "--port", str(taken.getsockname()[1]))


async def test_a_port_is_taken_before_anything_is_served_on_it():
    from kubed.http.serving.server import _listening

    (first,) = await _listening("127.0.0.1", 0)
    with first, pytest.raises(KubedError, match="can't listen"):
        await _listening("127.0.0.1", first.getsockname()[1])


# --- Whose endpoints ------------------------------------------------------------------

MODULE = """
from kubed.core import KubedModule, before, hook
from kubed.http import Assembling, api
@api.get("/whose/{it}")
async def whose(it: str): return "the module's"
@api.get("/metrics")
async def metrics(): return "metrics"
@api.get("/app/{rest:path}")
async def rest(rest: str): return "rest"
class Plug(KubedModule):
    @hook(Assembling)
    def more(self, http: Assembling):
        http.app.add_api_route("/more", lambda: "more")
"""
OWN = """
@api.get("/app/{name}")
async def named(name: str): return name
@api.get("/app/me")
async def me(): return "me"
@api.get("/whose/{name}")
async def whose(name: str): return "the app's"
"""


def test_a_modules_count_where_it_is_loaded_and_the_apps_own_go_first(
    make, serving, written
):
    plug = written.load("plug.module", MODULE)
    one, _ = make(OWN + "move(Endpoint, 'GET /metrics', 'GET /internal/metrics')")
    two, _ = make("@api.get('/two')\nasync def two(): return 2", name="other")
    one.load(plug.Plug)
    with serving(one) as http:
        paths = ("app/me", "app/bob", "app/a/b", "whose/x", "internal/metrics", "more")
        got = [http.get(f"/{each}").json() for each in paths]
        assert got == ["me", "bob", "rest", "the app's", "metrics", "more"]
        assert http.get("/metrics").status_code == 404
        assert http.get("/two").status_code == 404
        assert "/whose/{it}" not in http.get("/openapi.json").json()["paths"]
    with serving(two) as http:
        assert http.get("/two").json() == 2
        assert http.get("/app/me").status_code == 404


def test_one_path_under_two_names_is_an_error(make):
    app, _ = make(
        "@api.get('/a/{x}')\nasync def one(x): ...\n@api.get('/a/{y}')\nasync def two(y): ..."
    )
    with pytest.raises(
        KubedError, match=r"/a/\{x\} and /a/\{y\} are one path.*one.*two"
    ):
        app.run("serve")


def test_an_endpoint_can_be_a_method(make, serving):
    app, _ = make("""
    class Db: name = "db"
    @service
    class Agents:
        def __init__(self, db: Db): self.db = db
        @api.get("/agents/{name}")
        async def one(self, name: str, short: bool = False) -> str:
            return f"{name} of {self.db.name}"
        @api.get("/agents")
        def many(self) -> list[str]: return [self.db.name]
        @api.get("/stream")
        async def stream(self, db: Db):
            return StreamingResponse(iter([self.db.name, str(self.db is db)]))
    """)
    with serving(app) as http:
        assert http.get("/agents/ann").json() == "ann of db"
        assert http.get("/agents").json() == ["db"]
        assert http.get("/stream").text == "dbTrue"
        paths = http.get("/openapi.json").json()["paths"]
    asked = paths["/agents/{name}"]["get"]["parameters"]
    assert [each["name"] for each in asked] == ["name", "short"]
    assert "parameters" not in paths["/agents"]["get"]
    assert "self" not in str(paths)


def test_a_module_that_a_hook_loads_late_still_has_its_endpoints(
    make, serving, written
):
    written.write("plug.module", MODULE)
    app, _ = make(
        """
        @before("serve")
        def choose(modules: Modules):
            from plug.module import Plug
            modules.load(Plug)
        """
    )
    with serving(app) as http:
        assert http.get("/metrics").json() == "metrics"


# --- What is put in -------------------------------------------------------------------

GUARD = """
from starlette.middleware.cors import CORSMiddleware
class Service:
    name = "service"
class TooMany(KubedError): ...
@hook(Assembling)
async def put_in(http: Assembling, service: Service):
    @http.app.get("/put")
    def put(): return service.name
    @http.app.middleware("http")
    async def guard(request, call_next):
        if "no" in request.query_params: raise Denied("you may not")
        return await call_next(request)
    http.app.add_middleware(CORSMiddleware, allow_origins=["*"])
    http.statuses[TooMany] = 429
@api.get("/many")
async def many(): raise TooMany("later")
@api.get("/bug")
async def bug(): raise ValueError("hunter2")
"""


def test_what_a_hook_puts_in_is_served(make, serving, caplog):
    app, _ = make(GUARD)
    with serving(app, "--allowed-origins", "*", "--no-auth-enabled") as http:
        http.headers["Origin"] = "http://app.example.com"
        assert http.get("/put").json() == "service"
        refused = http.get("/put?no=1")
        assert (refused.status_code, refused.json()["code"]) == (403, "denied")
        for path, status in (("/many", 429), ("/bug", 500)):
            got = http.get(path)
            assert got.status_code == status
            assert got.headers["access-control-allow-origin"] == "*"
    bugs = [each for each in caplog.records if each.exc_info]
    assert [each.getMessage() for each in bugs] == ["GET /bug failed"]  # and once


@pytest.mark.parametrize("where", ["start", "end"])
def test_a_lifespan_that_fails_ends_the_app_with_its_error(make, where, caplog):
    app, _ = make(
        f"""
        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def life(app):
            if {where!r} == "start": raise Unavailable("it can't")
            yield
            raise Unavailable("it can't")
        @hook(Assembling)
        def put_in(http: Assembling):
            http.app.router.lifespan_context = life
        @worker(every=0.3)
        async def stops(run: Run, seen=[]):
            seen.append(1)
            if len(seen) > 1: run.stop()
        @before("serve")
        async def begin(workers: Workers): await workers.start_all()
        @after("serve")
        async def ends(workers: Workers): await workers.stop_all()
        @api.get("/x")
        async def x(): ...
        """
    )
    with pytest.raises(Unavailable, match="it can't"):
        app.run("serve", "--port", "0")
    assert not _said(caplog, "Traceback")


# --- The log --------------------------------------------------------------------------


def test_the_line_of_a_request_has_no_token(make, serving, caplog):
    app, _ = make(
        """
        from starlette.routing import Mount, Route
        from starlette.responses import PlainTextResponse
        @api.get("/reset/{token}")
        async def reset(token: str): ...
        @hook(Assembling)
        def put_in(http: Assembling):
            http.app.mount("/files", lambda scope, receive, send:
                PlainTextResponse("x")(scope, receive, send))
            http.app.add_route("/plain/{token}", lambda request: PlainTextResponse("x"))
            @http.app.websocket("/ws/{token}")
            async def ws(socket: WebSocket, token: str):
                await socket.accept()
                await socket.send_text(await socket.receive_text())
        """
    )
    from websockets.sync.client import connect

    with serving(app, "--log-level", "debug") as http:
        for path in (
            "reset/hunter2",
            "hunter2",
            "files/hunter2",
            "openapi.json",
            "plain/hunter2",
        ):
            http.get(f"/{path}?token=hunter2")
        where = f"ws://127.0.0.1:{http.base_url.port}/ws/hunter2?token=hunter2"
        with connect(where) as socket:
            socket.send("hi")
            assert socket.recv() == "hi"
        time.sleep(0.1)
    lines = [each for each in caplog.records if each.name == "kubed.http.requests"]
    assert [each.getMessage() for each in lines] == [
        "GET /reset/{token} 200",
        "GET (no route) 404",
        "GET /files/... 200",
        "GET /openapi.json 200",
        "GET /plain/{token} 200",
        "WEBSOCKET /ws/{token} 101",
    ]
    clients = ("http", "websockets.client")  # those of this test
    ours = [each for each in caplog.records if not each.name.startswith(clients)]
    assert not [each for each in ours if "hunter2" in each.getMessage()]


def test_a_request_is_no_line_unless_it_is_asked_for(make, serving, caplog):
    app, _ = make("@api.get('/x')\nasync def x(): ...")
    with serving(app) as http:
        http.get("/x")
    assert not _said(caplog, "GET /x")
    with serving(app, "--log-levels", "kubed.http.requests=info") as http:
        http.get("/x")
    assert _said(caplog, "GET /x 200")


def test_a_bug_is_logged_once_with_its_secret_masked(make, serving, caplog, capsys):
    app, _ = make(
        """
        from pydantic import SecretStr
        key("password", SecretStr)
        @api.get("/x")
        async def x(password: Property[SecretStr]):
            raise ValueError(f"with {password.get_secret_value()}")
        """
    )
    with serving(app, "--password", "hunter2hunter2") as http:
        assert http.get("/x").status_code == 500
    err = capsys.readouterr().err
    assert err.count("Traceback") == err.count("ValueError: with ***") == 1
    assert "hunter2" not in err


def test_what_is_mounted_does_not_say_how_a_bug_of_the_app_is_answered(make, serving):
    app, _ = make(
        """
        from fastapi import FastAPI
        inner = FastAPI(exception_handlers={Exception: lambda request, error: None})
        async def fails(scope, receive, send):
            scope["app"] = inner
            raise ValueError
        @hook(Assembling)
        def put_in(http: Assembling): http.app.mount("/in", fails)
        """
    )
    with serving(app) as http:
        assert http.get("/in/x").json() == {
            "title": "Internal Server Error",
            "status": 500,
        }


# --- Stopping, by a real signal -------------------------------------------------------

STREAMS = """
@provide
async def feed() -> Feed: return Feed()
@command
def nomore(feed: Feed): print("closed", flush=True)
@api.get("/stream/{n}")
async def stream(n: int, feed: Feed):
    async def parts():
        try:
            for i in range(n):
                yield f"{i} "
                await asyncio.sleep(0.1)
        finally:
            print("ended", flush=True)
    return StreamingResponse(parts())
@api.get("/slow")
async def slow(): await asyncio.sleep(60)
if __name__ == "__main__":
    app = App("acme", version="1")
    code = app.run(*sys.argv[1:])
    app.run("nomore")
    sys.exit(code)
"""

SERVE = ("serve", "--port", "0", "--graceful-timeout", "1.5")


@pytest.fixture
def script(tmp_path):
    file = tmp_path / "main.py"
    before = "class Feed: ...\n"
    file.write_text(HEAD + before + STREAMS)
    running = subprocess.Popen(
        [sys.executable, str(file), *SERVE],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines = []
    for line in running.stderr:
        lines.append(line)
        if "listening on" in line:
            break
    assert lines and "listening on" in lines[-1], lines
    yield running, lines[-1].split()[-1]
    running.kill()
    running.communicate()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_a_stream_that_has_begun_is_finished(script, number):
    running, base = script
    with httpx2.stream("GET", f"{base}/stream/8") as got:
        parts = got.iter_text()
        first = next(parts)
        running.send_signal(number)
        assert first + "".join(parts) == "0 1 2 3 4 5 6 7 "
    out, err = running.communicate(timeout=10)
    assert running.returncode == 0
    assert out == "ended\nclosed\n"
    assert "ERROR" not in err
    assert f"on {number.name}" in err
    with pytest.raises(httpx2.ConnectError):
        httpx2.get(f"{base}/stream/1")


def test_what_takes_too_long_is_cut_off_before_anything_is_closed(script):
    running, base = script
    answers = []
    slow = threading.Thread(
        target=lambda: answers.append(httpx2.get(f"{base}/slow", timeout=20))
    )
    slow.start()
    at = time.monotonic()
    with httpx2.stream("GET", f"{base}/stream/900", timeout=20) as got:
        parts = got.iter_text()
        next(parts)
        running.send_signal(signal.SIGTERM)
        with pytest.raises(httpx2.RemoteProtocolError):
            "".join(parts)
    out, err = running.communicate(timeout=10)
    slow.join(10)
    assert time.monotonic() - at < 3
    assert running.returncode == 0
    assert out == "ended\nclosed\n"
    assert answers[0].json() == {"title": "Service Unavailable", "status": 503}
    assert "GET /stream/{n} was cut off: the app had to stop" in err
    assert "Traceback" not in err


# --- What it costs --------------------------------------------------------------------


@pytest.mark.parametrize("words", ["'idle'", "'--help'"])
def test_a_command_that_does_not_serve_loads_none_of_it(words):
    code = f"""
import sys
from kubed.core import App, command
from kubed.http import Assembling, api
@api.get("/x")
def x(): ...
@command
def idle(): ...
app = App("a", version="1")
app.run({words})
assert "http" in app.modules.installed
heavy = {{"fastapi", "starlette", "uvicorn", "pydantic", "anyio"}} & set(sys.modules)
assert not heavy, heavy
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
