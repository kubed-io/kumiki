"""An app in a file of its own, and a client of it while it serves."""

from __future__ import annotations

import textwrap
import threading
import time
from contextlib import contextmanager

import httpx2
import pytest
from app_ends import again, stop

from kubed.core import App, KubedModule
from kubed.http.module import HttpModule

_HEAD = """
from __future__ import annotations
from typing import Annotated
from fastapi import APIRouter, FastAPI, Request, WebSocket
from starlette.requests import HTTPConnection
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.staticfiles import StaticFiles
from kubed.core import *
from kubed.core import App, KubedError
from kubed.http import Assembling, Endpoint, api, make_app
from kubed.server import Server
SEEN = []
"""


@pytest.fixture
def app_of(written, monkeypatch):
    """An app with ``source`` in its file, and nothing set but what the test sets."""
    assert issubclass(HttpModule, KubedModule)  # imported above, or it is forgotten
    for name in ("AUTH_ENABLED", "AUTH_TOKEN", "AUTH_PREVIOUS_TOKEN", "OIDC_ISSUER"):
        monkeypatch.delenv(name, raising=False)

    def made(source, name="acme", **given):
        file = f"{name}_app.main"
        module = written.load(file, _HEAD + textwrap.dedent(source))
        return App(name, file=file, version="1.2.3", **given), module

    return made


def _new(app):
    return app if app._runner is None else again(app)


@pytest.fixture
def serving(caplog):
    @contextmanager
    def run(app, *words, code=0, command="serve"):
        """A client of ``app`` while it serves. In a thread, it has no signals."""
        caplog.clear()
        ended = []

        def go():
            try:
                ended.append(app.run(command, "--port", "0", *words))
            except BaseException as error:  # noqa: BLE001 - the test looks at it
                ended.append(error)

        thread = threading.Thread(target=go)
        thread.start()
        try:
            until = time.monotonic() + 20
            while not (said := said_in(caplog, "listening on")) and not ended:
                assert time.monotonic() < until
                time.sleep(0.01)
            assert said, ended
            port = said[0].rpartition(":")[2]
            with httpx2.Client(base_url=f"http://127.0.0.1:{port}") as http:
                yield http
        finally:
            stop(app)
            thread.join(20)
        assert ended == [code]

    return run


@pytest.fixture
def served(serving):
    """The same for one that may have served before. What it has read stays, so it is as
    another process would have it."""
    return lambda app, *words, **given: serving(_new(app), *words, **given)


@pytest.fixture
def starts():
    """Serves an app that ought not to start. One that does is told to stop, so that the
    test fails and doesn't hang."""

    def run(app, *words):
        app = _new(app)
        later = threading.Timer(5, stop, [app])
        later.start()
        try:
            return app.run("serve", "--port", "0", *words)
        finally:
            later.cancel()

    return run


def said_in(caplog, text):
    return [m for each in caplog.records if text in (m := each.getMessage())]


@pytest.fixture
def said(caplog):
    """The lines of the log with ``text`` in them."""
    return lambda text: said_in(caplog, text)
