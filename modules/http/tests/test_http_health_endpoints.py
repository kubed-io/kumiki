"""``/health``, ``/started`` and ``/ready`` of an app on the core."""

from __future__ import annotations

import logging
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
from app_ends import stop

from kubed.core import App, KubedError, KubedModule
from kubed.http.module import HttpModule

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, sys
from kubed.core import *
from kubed.core import App
from kubed.http import Assembling, Endpoint, api
from kubed.server import Draining
SEEN = []
"""
API = "@api.get('/hi')\nasync def hi(): return 'hi'\n"
WORKER = """
@worker(every=0.01)
async def poll(): SEEN.append(1)
@before("serve")
async def begin(workers: Workers): await workers.start_all()
@after("serve")
async def ends(workers: Workers): await workers.stop_all()
"""


@pytest.fixture
def make(written):
    assert issubclass(HttpModule, KubedModule)

    def made(*sources, load=None):
        file = "acme_probes.main"
        module = written.load(file, HEAD + "".join(map(textwrap.dedent, sources)))
        app = App("acme", file=file, version="1.2.3")
        if load:
            app.load(load)
        return app, module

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
            with httpx2.Client(base_url=said[0].split()[-1]) as http:
                yield http
        finally:
            stop(app)
            thread.join(20)
        assert ended == [0]

    return run


def _said(caplog, text):
    return [m for each in caplog.records if text in (m := each.getMessage())]


def _until(http, path, status):
    until = time.monotonic() + 10
    while (answer := http.get(path)).status_code != status:
        assert time.monotonic() < until, answer.text
        time.sleep(0.01)
    return answer


# --- What they say --------------------------------------------------------------------


def test_an_app_with_nothing_to_wait_for_is_ready_at_once(make, serving):
    app, _ = make(API)
    with serving(app) as http:
        for path in ("/health", "/started", "/ready"):
            answer = http.get(path)
            assert (answer.status_code, answer.json()) == (200, {"checks": {}})
            assert answer.headers["cache-control"] == "no-store"
            assert path not in http.get("/openapi.json").json()["paths"]


def test_what_fails_is_named_and_why_is_for_the_log(make, serving, caplog):
    app, module = make(
        API,
        """
        @hook(Ready)
        async def has_room():
            if not SEEN: raise Unavailable("no room", detail="on /dev/secret")
        """,
    )
    with serving(app) as http:
        for _ in range(3):
            answer = http.get("/ready")
        assert answer.status_code == 503
        assert answer.headers["content-type"] == "application/problem+json"
        assert answer.json() == {
            "title": "Service Unavailable",
            "status": 503,
            "checks": {"has_room": "failed"},
        }
        assert http.get("/started").status_code == 200
        assert http.get("/health").status_code == 200
        module.SEEN.append(1)
        assert http.get("/ready").json() == {"checks": {"has_room": "ok"}}
        module.SEEN.clear()
        assert http.get("/ready").status_code == 503
        assert http.get("/started").json() == {"checks": {}}
    assert len(_said(caplog, "not ready: has_room")) == 2


def test_while_it_stops_it_is_alive_and_not_ready(make, serving):
    """A hook that waits gives Kubernetes the time to send its requests elsewhere."""
    app, module = make(
        API,
        """
        @hook(Draining)
        async def drain():
            while len(SEEN) < 1: await asyncio.sleep(0.01)
        """,
    )
    with serving(app) as http:
        assert http.get("/ready").status_code == 200
        stop(app)
        answer = _until(http, "/ready", 503)
        assert answer.json()["checks"] == {"stopping": "failed"}
        assert http.get("/health").status_code == 200
        assert http.get("/hi").json() == "hi"
        module.SEEN.append(1)


# --- The app's own in their place -----------------------------------------------------


def test_an_endpoint_of_the_apps_own(make, serving):
    app, _ = make(
        """
        @hook(Ready)
        def one(): raise Unavailable("no")

        @api.get("/ready")
        async def ready(checks: Checks):
            return await checks.ready()

        @api.get("/{page}")
        async def page(page: str): return page
        """
    )
    with serving(app) as http:
        assert http.get("/ready").json() == {"one": False}
        assert http.get("/health").json() == {"checks": {}}
        assert http.get("/other").json() == "other"


def test_removed_and_moved(make, serving):
    app, _ = make(
        API + "remove(Endpoint, 'GET /started')\n"
        "move(Endpoint, 'GET /health', 'GET /healthz')\n"
    )
    with serving(app) as http:
        assert http.get("/started").status_code == 404
        assert http.get("/health").status_code == 404
        assert http.get("/healthz").status_code == 200
        assert http.get("/ready").status_code == 200


@pytest.mark.parametrize(
    "put_in",
    [
        "http.app.get('/health')(lambda: 'mine')",
        "r = APIRouter(); r.get('/health')(lambda: 'mine'); http.app.include_router(r)",
    ],
)
def test_what_a_hook_puts_in_goes_before_it(make, serving, put_in):
    app, _ = make(
        f"""
        from fastapi import APIRouter
        from starlette.responses import PlainTextResponse

        @hook(Assembling)
        def mine(http: Assembling):
            {put_in}
            http.app.get("/{{page}}")(lambda page: page)
            http.app.mount("/", PlainTextResponse("all"))
        """
    )
    with serving(app) as http:
        assert http.get("/health").json() == "mine"
        assert http.get("/ready").json() == {"checks": {}}
        assert http.get("/else").json() == "else"


# --- The port (RULE-123) --------------------------------------------------------------


@pytest.mark.parametrize("module", ["http", HttpModule])
def test_an_app_with_workers_that_loads_it_answers(make, serving, module):
    app, _ = make(WORKER, load=module)
    with serving(app) as http:
        answer = _until(http, "/ready", 200)
        assert answer.json() == {"checks": {"worker poll": "ok"}}


NO_PORT = """
@command
async def work(workers: Workers): await workers.run()
@worker(every=0.01)
async def go(app: Run):
    SEEN.append(1)
    app.stop()
"""


def test_it_opens_no_port_when_a_module_brought_it(make, written, caplog, monkeypatch):
    monkeypatch.setenv("PORT", "nonsense")  # which nobody reads
    bringer = written.load(
        "acme_bringer",
        "from kubed.core import KubedModule, Modules\n"
        "from kubed.http.module import HttpModule\n"
        "class Bringer(KubedModule):\n"
        "    def on_load(self): self.container.values[Modules].load(HttpModule)\n",
    )
    app, module = make(NO_PORT, load=bringer.Bringer)
    assert app.run("work") == 0
    assert module.SEEN
    assert not _said(caplog, "listening")


def test_it_opens_no_port_without_the_probes(make, caplog, monkeypatch):
    monkeypatch.setenv("PORT", "nonsense")
    paths = ("health", "started", "ready")
    gone = "".join(f"remove(Endpoint, 'GET /{each}')\n" for each in paths)
    app, _ = make(gone + NO_PORT, load="http")
    assert app.run("work") == 0
    assert not _said(caplog, "listening")


def test_an_app_with_nothing_has_nothing_to_serve_all_the_same(make):
    app, _ = make("@hook(Ready)\ndef one(): ...", load="http")
    with pytest.raises(KubedError, match="serve needs a Server, and there is none"):
        app.run("serve")


# --- The log --------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["info", "debug"])
def test_the_line_of_a_probe_is_quiet(make, serving, caplog, level):
    app, _ = make(API)
    with serving(app, "--log-levels", f"kubed.http.requests={level}") as http:
        for path in ("/health", "/started", "/ready", "/hi"):
            http.get(path)
    found = [r for r in caplog.records if r.name == "kubed.http.requests"]
    assert len(found) == (1 if level == "info" else 4)
    assert all(r.levelno == logging.DEBUG for r in found[:-1])


# --- In a process of its own ----------------------------------------------------------


def test_the_loop_is_asked_by_a_real_process(tmp_path):
    """It ends well when it is told to while a check hangs."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    (tmp_path / "acme.py").write_text(
        HEAD
        + "@hook(Ready)\nasync def hangs(): await asyncio.Event().wait()\n"
        + WORKER
        + "if __name__ == '__main__':\n"
        "    app = App('acme', version='1')\n"
        "    app.load('http')\n"
        f"    sys.exit(app.run('serve', '--port', '{port}'))\n"
    )
    with subprocess.Popen(
        [sys.executable, "acme.py"], cwd=tmp_path, stderr=subprocess.PIPE, text=True
    ) as process:
        for line in process.stderr:
            if "listening on" in line:
                break
        began = time.monotonic()
        answer = httpx2.get(f"http://127.0.0.1:{port}/ready")
        assert time.monotonic() - began < 1  # what Kubernetes waits
        assert answer.json()["checks"] == {"hangs": "failed", "worker poll": "ok"}
        process.send_signal(signal.SIGTERM)
        rest = process.stderr.read()
    assert process.returncode == 0
    assert "has stopped" in rest
    assert "Traceback" not in rest
