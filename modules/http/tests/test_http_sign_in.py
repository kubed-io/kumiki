"""``@api.sign_in``: an app that finds out by itself who asks (SIGN-38)."""

from __future__ import annotations

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from kubed.core.errors import Missing, Miswired

pytestmark = pytest.mark.unit

TOKEN = "0123456789abcdef0123456789abcdef"

KEYS = """
class ApiKeys:
    async def owner_of(self, key): return {"k-1": "ann", "k-2": "bob"}.get(key)

@api.sign_in
async def who(asked: HTTPConnection, keys: ApiKeys, header: str = "x-api-key") -> Principal | None:
    owner = await keys.owner_of(asked.headers.get(header, ""))
    roles = {"editor"} if owner == "bob" else ()
    return Principal("key", owner, roles=roles) if owner else None
"""
ME = """
@api.get("/me")
def me(who: Principal) -> str: return f"{who.kind} {who.subject} {who.admin}"
@api.get("/hello")
@public
async def hello(who: Principal) -> str: return who.subject
@api.delete("/all")
@requires("editor")
async def wipe() -> str:
    SEEN.append("wiped")
    return "wiped"
"""


def _status(http, path="/me", key=None, method="GET", **headers):
    given = headers | ({"x-api-key": key} if key else {})
    return http.request(method, path, headers=given).status_code


def test_it_takes_the_place_of_the_token(app_of, served, said):
    app, module = app_of(KEYS + ME)
    with served(app, "--auth-token", TOKEN) as http:
        sent = {"authorization": f"Bearer {TOKEN}"}
        assert (_status(http), _status(http, **sent)) == (401, 401)
        assert http.get("/me", headers={"x-api-key": "k-1"}).json() == "key ann False"
        assert http.get("/hello").json() == "nobody"
        assert http.get("/hello", headers={"x-api-key": "k-2"}).json() == "bob"
        assert _status(http, "/all", "k-1", "DELETE") == 403
        assert module.SEEN == []
        assert _status(http, "/all", "k-2", "DELETE") == 200
    assert said("sign-in:") == ["sign-in: the app's own"]
    assert said("counts only if the app's own sign-in reads it")


def test_it_is_enough_to_be_closed_and_reached_by_others(app_of, served, said):
    app, _ = app_of(KEYS + ME)
    words = "--host", "0.0.0.0", "--public-url", "https://acme.example.com"
    for more in ((), ("--auth-enabled",)):
        with served(app, *words, *more) as http:
            assert (_status(http), _status(http, key="k-1")) == (401, 200)
        assert not said("is an admin")


def test_who_runs_the_app_can_turn_it_off(app_of, served):
    app, _ = app_of(KEYS + ME)
    with served(app, "--no-auth-enabled") as http:
        assert http.get("/me").json() == "anonymous anonymous True"


@pytest.mark.parametrize("how", ["def", "async def"])
def test_on_a_method_and_in_a_thread(app_of, served, how):
    app, _ = app_of(
        f"""
        import threading
        @service
        class Desk:
            @api.sign_in
            {how} who(self, asked: HTTPConnection, current: Principal):
                SEEN.append((current.kind, threading.current_thread().name))
                name = asked.query_params.get("as")
                return Principal("desk", name) if name else None
        """
        + ME.replace("\n", "\n        ")
    )
    with served(app) as http:
        assert _status(http) == 401
        assert http.get("/me?as=ann").json() == "desk ann False"
    import acme_app.main as module

    kinds, threads = zip(*module.SEEN, strict=True)
    assert set(kinds) == {"nobody"}  # until it has said who it is
    assert all(name.startswith("asyncio_") for name in threads) is (how == "def")


def test_a_websocket_is_asked_about_too(app_of, served):
    app, _ = app_of(
        KEYS
        + """
@hook("http:assembling")
def more(http: Assembling):
    async def live(ws: WebSocket):
        await ws.accept()
        await ws.send_text(ws.scope["kubed.principal"].subject)
        await ws.close()
    http.app.add_api_websocket_route("/live", live)
"""
    )
    with served(app) as http:
        url = f"ws://127.0.0.1:{http.base_url.port}/live"
        with connect(url, additional_headers={"x-api-key": "k-1"}) as live:
            assert live.recv() == "ann"
        with pytest.raises(InvalidStatus):
            connect(url)


def test_its_needs_are_built_for_each_and_closed(app_of, served):
    app, module = app_of(
        """
        @provide(lifetime=TRANSIENT)
        class Db:
            async def __aenter__(self): SEEN.append("open"); return self
            async def __aexit__(self, *error): SEEN.append("closed")
        @api.sign_in
        async def who(asked: HTTPConnection, db: Db):
            SEEN.append("asked")
            return Principal("db", "ann")
        @api.get("/me")
        async def me(db: Db): SEEN.append("answered")
        """
    )
    with served(app) as http:
        assert _status(http) == 200
    one = ["open", "asked", "closed"]
    assert [*one, "open", "answered", "closed"] == module.SEEN


def test_a_modules_counts_where_it_is_loaded_and_the_apps_goes_before(
    app_of, served, written
):
    plug = written.load(
        "plug",
        """
        from kubed.core import KubedModule, Principal
        from kubed.http import api
        class Plug(KubedModule): ...
        @api.sign_in
        def who(asked): return Principal("plug", "its")
        """,
    )
    app, _ = app_of(ME, name="first")
    with served(app) as http:
        assert http.get("/me").json() == "anonymous anonymous True"
    for source, says in ((ME, "plug its False"), (KEYS + ME, "key ann False")):
        app, _ = app_of(source, name=f"app{len(source)}")
        app.load(plug.Plug)
        with served(app) as http:
            assert http.get("/me", headers={"x-api-key": "k-1"}).json() == says


@pytest.mark.parametrize(
    ("source", "says", "kind"),
    [
        ("def who(): ...", "fills a parameter: none", Miswired),
        ("def who(asked, other): ...", "fills a parameter: asked, other", Miswired),
        ("def who(asked): ...\n@api.sign_in\ndef two(asked): ...", "twice", Missing),
    ],
)
def test_one_that_cant_be_called_ends_the_start(app_of, starts, source, says, kind):
    app, _ = app_of(f"{ME}\n@api.sign_in\n{source}")
    with pytest.raises(kind, match=says):
        starts(app)


def test_the_line_of_a_request_has_who_it_was(app_of, served, caplog):
    app, _ = app_of(
        """
        @api.sign_in
        def who(asked): return Principal("x", "ann\\nroot GET /x 200")
        @api.get("/me")
        @requires("editor")
        async def me(): ...
        """
    )
    from kubed.core.logs import setup

    with served(app, "--log-levels", "kubed.http.requests=info") as http:
        assert _status(http) == 403
    # The line is written once the answer is out, so it is there when this has stopped.
    lines = [each for each in caplog.records if each.name == "kubed.http.requests"]
    written = [setup.LOGS.handler.format(each) for each in lines]
    assert [each.getMessage() for each in lines] == ["GET /me 403"]
    assert lines[0].who.startswith("ann")
    assert "\n" not in written[0]
