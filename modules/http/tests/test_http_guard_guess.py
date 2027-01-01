"""What the guard foresees is what the router runs, in apps that are made by chance."""

from __future__ import annotations

import random

import pytest
from fastapi import APIRouter, FastAPI
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Host, Mount, Route, Router

from kubed.core import Denied, KubedError, NotFound, Principal, public, requires
from kubed.http.auth import SignIn
from kubed.http.auth.guard import Guard

pytestmark = pytest.mark.unit

WHO = {
    "nobody": None,
    "reader": Principal("key", "ann"),
    "editor": Principal("key", "bob", roles={"editor"}),
    "admin": Principal("key", "eve", admin=True),
}
MARKS = {
    "public": (public, set(WHO)),
    "none": (lambda function: function, {"reader", "editor", "admin"}),
    "editor": (requires("editor"), {"editor", "admin"}),
    "admin": (requires(admin=True), {"admin"}),
}
PATHS = ("/a", "/b", "/a/b", "/a/a", "/", "/x/a", "/a/", "//a", "/a/../b", "/q/a/b")


class ByName(SignIn):
    async def who(self, asked):
        return WHO[asked.headers["who"]]


def _fill(chance, app, deep, ran):
    """Some routes of ``app``, and ``deep`` more levels below it."""
    for _ in range(chance.randint(1, 4)):
        path = "/" + chance.choice(["a", "b", "{x}", "{x:path}", "a/b", ""])
        methods = chance.sample(["GET", "POST", "HEAD", "DELETE"], 2)
        kinds = ["api", "route", "include", "mount", "host"]
        how = chance.choice(kinds if deep else kinds[:2])
        name = chance.choice([*MARKS])
        fastapis = isinstance(app, (FastAPI, APIRouter))
        if how == "api" and fastapis:
            app.add_api_route(path, _endpoint(name, ran), methods=methods)
        elif how in ("api", "route"):
            app.routes.append(Route(path, _plain(name, ran), methods=methods))
        elif how == "include" and fastapis:
            _fill(chance, inner := APIRouter(), deep - 1, ran)
            prefix = chance.choice(["/a", f"/{{y{deep}}}"])
            app.include_router(inner, prefix=prefix)
        else:
            inner = chance.choice([FastAPI, Starlette, Router])()
            _fill(chance, inner, deep - 1, ran)
            app.routes.append(Host("h", inner) if how == "host" else Mount("/a", inner))


def _endpoint(name, ran):
    async def endpoint():
        ran.append(name)

    return MARKS[name][0](endpoint)


def _plain(name, ran):
    async def plain(request):
        ran.append(name)
        return PlainTextResponse(name)

    return MARKS[name][0](plain)


@pytest.mark.parametrize("seed", range(40))
async def test_nobody_runs_what_the_mark_doesnt_let_him(seed):
    chance, ran = random.Random(seed), []
    app = FastAPI(openapi_url=None)
    _fill(chance, app, 3, ran)
    statuses = {KubedError: 500, Denied: 403, NotFound: 404}
    guard = Guard(app, ByName(), app.router, statuses)

    async def ask(path, method, host, who):
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "root_path": "",
            "query_string": b"",
            "headers": [(b"host", host), (b"who", who.encode())],
        }

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message): ...

        await guard(scope, receive, send)

    for _ in range(25):
        path = chance.choice(PATHS)
        method = chance.choice(["GET", "HEAD", "POST", "DELETE", "OPTIONS"])
        host = chance.choice([b"h", b"other"])
        for who in WHO:
            ran.clear()
            await ask(path, method, host, who)
            assert all(who in MARKS[name][1] for name in ran), (method, path, host, who)


@pytest.mark.parametrize("error", [ValueError("hunter2"), KeyError("x")])
async def test_a_route_that_cant_say_whether_it_answers_lets_nobody_in(error):
    ran, said = [], []

    class Broken(Route):
        def matches(self, scope):
            raise error

    async def inside(scope, receive, send):
        ran.append(scope["path"])

    async def send(message):
        said.append(message)

    router = Router([Broken("/a", lambda request: None)])
    guard = Guard(inside, ByName(), router, {})
    scope = {"type": "http", "method": "GET", "path": "/a", "query_string": b""}
    for who in WHO:
        await guard({**scope, "headers": [(b"who", who.encode())]}, None, send)
    assert ran == []
    assert {each["status"] for each in said if "status" in each} == {500}
    assert b"hunter2" not in b"".join(each.get("body", b"") for each in said)
