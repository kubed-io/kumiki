"""Signing in with an issuer, over a real port (SIGN-4, 16 to 24, 26, 39, 41 to 43, 46)."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx2
import jwt
import pytest
from an_issuer import (  # noqa: F401
    AUDIENCE,
    Issuer,
    as_jwk,
    issuer_fixture,
    key_for,
    rsa_key,
)

from kubed.core.errors import Misconfigured
from kubed.http.auth import keys as keys_of
from kubed.http.auth.keys import ALGORITHMS

pytestmark = pytest.mark.unit

TOKEN = "0123456789abcdef0123456789abcdef"

ME = """
@api.get("/me")
async def me(who: Principal) -> dict:
    SEEN.append(who)
    return {"kind": who.kind, "subject": who.subject, "name": who.name, "email": who.email,
            "roles": sorted(who.roles), "groups": sorted(who.groups),
            "scopes": sorted(who.scopes), "admin": who.admin}
@api.get("/hello")
@public
def hello(who: Principal) -> str: return f"hello {who.subject}"
@api.delete("/all")
@requires("editor")
async def wipe() -> str: return "wiped"
"""


@pytest.fixture
def closed(app_of, served, issuer):
    """A client of an app that takes the JWTs of ``issuer``."""
    app, module = app_of(ME)
    with served(app, *issuer.words) as http:
        http.seen = module.SEEN
        yield http


@pytest.fixture
def clock(monkeypatch):
    """The time as the keys have it, which a test can move on."""

    class Clock:
        on = 0.0

        def monotonic(self):
            return time.monotonic() + self.on

    its = Clock()
    monkeypatch.setattr(keys_of, "monotonic", its.monotonic)
    return its


def ask(http, token, path="/me", method="GET", **headers):
    headers = {"authorization": f"Bearer {token}"} | headers
    return http.request(method, path, headers=headers)


def status(http, token, *more, **headers):
    return ask(http, token, *more, **headers).status_code


def unsigned(header, claims, signature="AAAA"):
    parts = (json.dumps(each).encode() for each in (header, claims))
    texts = [base64.urlsafe_b64encode(each).rstrip(b"=").decode() for each in parts]
    return ".".join([*texts, signature])


# --- What turns it on -----------------------------------------------------------------


def test_an_issuer_closes_it_and_a_jwt_opens_it(app_of, served, issuer, said):
    app, _ = app_of(ME)
    with served(app, *issuer.words) as http:
        assert http.get("/me").status_code == 401
        assert http.get("/hello").json() == "hello nobody"
        found = ask(http, issuer.sign())
        assert (found.status_code, found.json()["kind"]) == (200, "oidc")
        assert ask(http, issuer.sign(), "/hello").json() == "hello u-1"
    assert said("sign-in") == ["sign-in: oidc"]


@pytest.mark.parametrize(
    ("words", "says"),
    [
        (["--oidc-issuer", "https://sso.example.com"], "audience isn't"),
        (["--oidc-audience", "acme"], "audience is set, and issuer isn't"),
        (["--oidc-jwks-uri", "https://sso.example.com/certs"], "issuer isn't"),
        (["--oidc-scopes", "a"], "issuer isn't"),
        (["--oidc-roles", "a"], "issuer isn't"),
        (["--oidc-admin-roles", "a"], "issuer isn't"),
        (["--auth-token", TOKEN, "--oidc-roles", "a"], "issuer isn't"),
        (["--auth-enabled"], "or oidc.issuer and oidc.audience"),
    ],
)
def test_half_an_issuer_ends_the_start(app_of, starts, words, says):
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=says) as failed:
        starts(app, *words)
    told = f"{failed.value} {failed.value.detail}"
    assert "sso.example.com" not in told and TOKEN not in told
    assert app.report(failed.value) == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("issuer", "sso.example.com"),
        ("issuer", "ftp://sso.example.com"),
        ("issuer", "https://"),
        ("issuer", "https://ann:hunter2@sso.example.com"),
        ("issuer", "https://sso.example.com?realm=main"),
        ("issuer", "https://sso.example.com:x"),
        ("issuer", "https://sso.example.com/a b"),
        ("jwks-uri", "data:application/json,{}"),
        ("scopes", 'a"b'),
        ("roles", " , "),
        ("header", "X-Jwt: x"),
    ],
)
def test_what_cant_be_meant_ends_the_start(app_of, starts, name, value):
    app, _ = app_of(ME)
    its = {"issuer": "https://sso.example.com", "audience": "acme", name: value}
    words = [each for k, v in its.items() for each in (f"--oidc-{k}", v)]
    with pytest.raises(
        Misconfigured, match=rf"oidc\.{name.replace('-', '_')}"
    ) as failed:
        starts(app, *words)
    assert "hunter2" not in f"{failed.value} {failed.value.detail}"


def test_what_has_a_default_stops_nothing_by_itself(app_of, served):
    app, _ = app_of(ME)
    with served(app, "--oidc-header", "X-Jwt", "--oidc-roles-claim", "groups") as http:
        assert http.get("/me").json()["kind"] == "anonymous"


def test_an_app_that_is_off_asks_no_issuer(app_of, served, issuer):
    app, _ = app_of(ME)
    with served(app, *issuer.words, "--no-auth-enabled") as http:
        assert ask(http, issuer.sign()).json()["kind"] == "anonymous"
    assert issuer.asked == []


def test_an_issuer_is_enough_for_a_public_address(app_of, served, issuer, said):
    app, _ = app_of(ME)
    words = "--auth-enabled", "--public-url", "https://acme.example.com"
    with served(app, *issuer.words, *words) as http:
        assert http.get("/me").status_code == 401
    assert not said("is an admin")


@pytest.mark.parametrize("hidden", ["jwt", "cryptography"])
def test_without_the_extra_it_says_what_to_install(
    app_of, starts, issuer, hidden, monkeypatch
):
    if hidden == "jwt":
        for name in [each for each in sys.modules if each.split(".")[0] == "jwt"]:
            monkeypatch.delitem(sys.modules, name)
        monkeypatch.setitem(sys.modules, "jwt", None)
    else:
        monkeypatch.setattr("jwt.algorithms.has_crypto", False)
    app, _ = app_of(ME)
    with pytest.raises(Misconfigured, match=r"pip install 'kubed-http\[oidc\]'"):
        starts(app, *issuer.words)


ISSUER = {"OIDC_ISSUER": "https://sso.example.com", "OIDC_AUDIENCE": "acme"}


@pytest.mark.parametrize(
    ("words", "env", "loads"),
    [
        (["idle"], ISSUER, "[]"),
        (["serve"], ISSUER, "['jwt']"),
        (["serve", "--no-auth-enabled"], ISSUER, "[]"),
        (["serve"], {"AUTH_TOKEN": TOKEN}, "[]"),
    ],
)
def test_only_an_app_that_serves_with_an_issuer_loads_pyjwt(
    tmp_path, words, env, loads
):
    (tmp_path / "small.py").write_text(
        "import sys\n"
        "from kubed.core import App, Container, command\n"
        "from kubed.server import Server\n"
        "from kubed.http import api\n"
        "def show(): print([m for m in ('jwt', 'cryptography') if m in sys.modules][:1])\n"
        "@command\n"
        "def idle() -> None: show()\n"
        "@api.get('/me')\n"
        "async def me() -> None: ...\n"
        "app = App('small', version='1', autoload=False)\n"
        "app.load('config')\n"
        "app.load('http')\n"
        "@command\n"
        "async def serve(box: Container) -> None:\n"
        "    server = await box.get(Server, 'http')\n"
        "    show()\n"
        "    del server\n"
        "sys.exit(app.run(*sys.argv[1:]))\n"
    )
    found = subprocess.run(
        [sys.executable, tmp_path / "small.py", *words],
        capture_output=True,
        text=True,
        env={"PATH": "", "PORT": "0", **env},
    )
    assert found.stdout.splitlines()[-1:] == [loads], found.stderr


def test_an_issuer_over_plain_http_is_a_warning(app_of, served, issuer, said):
    app, _ = app_of(ME)
    with served(app, *issuer.words):
        pass
    assert not said("anybody on the way")  # it is this machine's
    for more, name in (
        (["--oidc-issuer", "http://sso.example.com"], "issuer"),
        (["--oidc-jwks-uri", "http://sso.example.com/certs"], "jwks_uri"),
    ):
        with served(app, *issuer.words, *more):
            pass
        (line,) = said("anybody on the way")
        assert line.startswith(f"oidc.{name} is http://sso.example.com")


# --- What a JWT has to be -------------------------------------------------------------


def _now():
    return int(time.time())


GOOD = {
    "as it is": dict,
    "a list of audiences": lambda: {"aud": ["other", AUDIENCE]},
    "ended within the skew": lambda: {"exp": _now() - 20},
    "begins within the skew": lambda: {"nbf": _now() + 20},
    "a number with a fraction": lambda: {"exp": time.time() + 60.5},
    "at+jwt": lambda: {"header": {"typ": "at+jwt"}},
    "AT+JWT": lambda: {"header": {"typ": "AT+JWT"}},
    "application/at+jwt": lambda: {"header": {"typ": "application/at+jwt"}},
    "no typ": lambda: {"header": {"typ": None}},
    "no kid, and one key": lambda: {"header": {"kid": None}},
    "a jku, which is nobody's": lambda: {"header": {"jku": "http://127.0.0.1:9/x"}},
}


@pytest.mark.parametrize("name", GOOD)
def test_a_good_one_is_taken(closed, issuer, name):
    assert status(closed, issuer.sign(**GOOD[name]())) == 200


BAD = {
    "it ended": (lambda: {"exp": _now() - 40}, "ExpiredSignatureError"),
    "no exp": (lambda: {"exp": None}, "MissingRequiredClaimError"),
    "exp is a text": (lambda: {"exp": str(_now() + 300)}, "is no number"),
    "exp is true": (lambda: {"exp": True}, "ExpiredSignatureError"),
    "exp has no end": (lambda: {"exp": float("inf")}, "DecodeError"),
    "it hasn't begun": (lambda: {"nbf": _now() + 40}, "ImmatureSignatureError"),
    "nbf is a text": (lambda: {"nbf": "1"}, "is no number"),
    "another audience": (lambda: {"aud": "other"}, "InvalidAudienceError"),
    "a part of ours": (lambda: {"aud": "acm"}, "InvalidAudienceError"),
    "ours and more": (lambda: {"aud": "acme-admin"}, "InvalidAudienceError"),
    "a list of others": (lambda: {"aud": ["a", "b"]}, "InvalidAudienceError"),
    "a list in it": (lambda: {"aud": [[AUDIENCE]]}, "InvalidAudienceError"),
    "a map of audiences": (lambda: {"aud": {AUDIENCE: 1}}, "InvalidAudienceError"),
    "no audience": (lambda: {"aud": None}, "MissingRequiredClaimError"),
    "an empty one": (lambda: {"aud": []}, "MissingRequiredClaimError"),
    "another issuer": (lambda: {"iss": "https://evil.example.com"}, "InvalidIssuerError"),
    "a list of issuers": (lambda: {"iss": ["x"]}, "InvalidIssuerError"),
    "no issuer": (lambda: {"iss": None}, "MissingRequiredClaimError"),
    "logout": (lambda: {"header": {"typ": "logout+jwt"}}, "of another type"),
    "typ is a number": (lambda: {"header": {"typ": 1}}, "of another type"),
    "a key of somebody's": (lambda: {"key": rsa_key()}, "InvalidSignatureError"),
    "a name that isn't there": (lambda: {"header": {"kid": "x"}}, "no key of that name"),
    "a name that is a path": (lambda: {"header": {"kid": "../k1"}}, "no key of that"),
    "a name that is a list": (lambda: {"header": {"kid": ["k1"]}}, "can't be read"),
    "it asks for more": (lambda: {"header": {"crit": ["x"], "x": 1}}, "can't be read"),
    "RS512 for a key of RS256": (lambda: {"algorithm": "RS512"}, "another algorithm"),
    "nobody": (lambda: {"sub": None}, "it names nobody"),
    "blank": (lambda: {"sub": "  "}, "it names nobody"),
    "ours: admin": (lambda: {"sub": "admin"}, "somebody else here"),
    "ours: anonymous": (lambda: {"sub": "anonymous"}, "somebody else here"),
    "ours: nobody": (lambda: {"sub": "nobody"}, "somebody else here"),
    "ours: by name": (lambda: {"sub": "preferred_username:ann"}, "somebody else here"),
    "sub is a number": (lambda: {"sub": 7, "preferred_username": "x"}, "InvalidSubject"),
}  # fmt: skip


@pytest.mark.parametrize("name", BAD)
def test_one_that_is_wrong_in_one_thing_is_refused(closed, issuer, said, name):
    make, why = BAD[name]
    if name.startswith("RS512"):
        issuer.jwks = [as_jwk(issuer.keys["k1"], kid="k1", alg="RS256")]
    answer = ask(closed, issuer.sign(**make()))
    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert answer.json() == closed.get("/me").json()  # and not why
    (line,) = said("a JWT was refused")
    assert why in line
    assert closed.seen == []


def test_a_good_signature_says_whose_it_is_in_the_log_and_a_bad_one_doesnt(
    closed, issuer, said
):
    ask(closed, issuer.sign(sub="admin"))
    assert said("(sub 'admin')")
    forged = {"sub": "forged-sub", "iss": "forged-iss", "aud": "forged-aud"}
    head = {"kid": "forged-kid", "jku": "https://forged.example.com", "cty": "forged"}
    for more in ({}, {"header": head}, {"header": {"typ": "forged"}}):
        ask(closed, issuer.sign(key=rsa_key(), **forged, **more))
    ask(closed, issuer.sign(header={"crit": ["forged"]}))
    ask(closed, unsigned({"alg": "forged"}, forged))
    assert len(said("a JWT was refused")) == 6
    assert not said("forged")


def test_no_algorithm_that_the_token_chooses(closed, issuer, said):
    public = as_jwk(issuer.keys["k1"])
    claims = jwt.decode(issuer.sign(), options={"verify_signature": False})
    pem = issuer.keys["k1"].public_key()
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    text = pem.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    import hashlib
    import hmac

    for algorithm in ("HS256", "hs256", "none", "None", "nOnE", "", None, ["RS256"], 1):
        token = unsigned({"alg": algorithm, "kid": "k1"}, claims)
        assert status(closed, token) == 401, algorithm
        assert status(closed, token.rpartition(".")[0] + ".") == 401, algorithm
    for secret in (text, text.strip(), json.dumps(public).encode(), b""):
        head = unsigned({"alg": "HS256", "kid": "k1"}, claims).rpartition(".")[0]
        digest = hmac.new(secret, head.encode(), hashlib.sha256).digest()
        its = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert status(closed, f"{head}.{its}") == 401
    assert closed.seen == []
    assert issuer.fetches == 0  # none of them was worth asking for


def test_a_secret_among_the_keys_signs_nothing(closed, issuer):
    secret = base64.urlsafe_b64encode(b"s" * 32).rstrip(b"=").decode()
    issuer.jwks = [
        {"kty": "oct", "k": secret, "kid": "s", "alg": "HS256"},
        *issuer._jwks(),
    ]
    token = issuer.sign(key=b"s" * 32, algorithm="HS256", header={"kid": "s"})
    assert status(closed, token) == 401
    assert status(closed, issuer.sign()) == 200


def test_a_key_that_comes_with_the_token_isnt_looked_at(closed, issuer):
    with_it = Issuer("/evil")
    mine = with_it.keys["k1"]
    try:
        for header in (
            {"jwk": as_jwk(mine)},
            {"jku": f"{with_it.url}/certs"},
            {"x5u": f"{with_it.url}/certs"},
            {"x5c": ["AAAA"]},
            {"jku": f"{with_it.url}/certs", "kid": None},
            {"jku": f"{with_it.url}/certs", "kid": f"{with_it.url}/certs"},
        ):
            assert status(closed, issuer.sign(key=mine, header=header)) == 401, header
        assert with_it.asked == []
    finally:
        with_it.close()


@pytest.mark.parametrize("algorithm", ALGORITHMS)
def test_each_algorithm_of_ours(closed, issuer, algorithm):
    issuer.keys = {"k1": key_for(algorithm)}
    for named in ({}, {"alg": algorithm}):
        issuer.jwks = [as_jwk(issuer.keys["k1"], algorithm, kid="k1", **named)]
        assert status(closed, issuer.sign(algorithm=algorithm)) == 200


def test_a_short_key_is_none(closed, issuer, said):
    import warnings

    issuer.keys = {"k1": rsa_key(1024)}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert status(closed, issuer.sign()) == 401
    assert said("InvalidKeyError")


@pytest.mark.parametrize(
    "token",
    ["opaque", "a.b", "a.b.c", "....",  "a.b.c.d.e", "Ä.Ä.Ä", "x" * 9000,
     unsigned({"alg": "RS256", "kid": "k1", "b64": False, "crit": ["b64"]}, {}),
     "W10.W10.AAAA", "bnVsbA.e30.AAAA", "[" * 999],
)  # fmt: skip
def test_what_is_no_jwt_is_refused_and_no_error(closed, token, said):
    sent = (b"authorization", f"Bearer {token}".encode())
    assert closed.get("/me", headers=[sent]).status_code == 401
    assert said("a JWT was refused: it can't be read as one")


async def test_a_claim_of_many_levels_is_refused_and_no_error(issuer):
    from starlette.requests import HTTPConnection

    from kubed.http.auth.issuer import ByIssuer
    from kubed.http.auth.settings import OidcSettings

    key = issuer.keys["k1"]
    deep = b"[" * 20_000 + b"]" * 20_000
    token = jwt.api_jws.encode(b'{"a":' + deep + b"}", key, "RS256", {"kid": "k1"})
    # Not over HTTP: a header this long is refused by uvicorn when it comes in parts.
    asked = HTTPConnection(
        {"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())]}
    )
    settings = OidcSettings()
    settings.issuer, settings.audience = issuer.url, ["acme"]
    assert await ByIssuer(settings).who(asked) is None


# --- Who it is ------------------------------------------------------------------------


def test_who_it_names(closed, issuer):
    token = issuer.sign(
        preferred_username="ann",
        email="ann@example.com",
        email_verified=True,
        roles=["reader", 7, "", "editor"],
        groups=["/staff"],
        scope="openid acme",
    )
    assert ask(closed, token).json() == {
        "kind": "oidc",
        "subject": "u-1",
        "name": "ann",
        "email": "ann@example.com",
        "roles": ["editor", "reader"],
        "groups": ["/staff"],
        "scopes": ["acme", "openid"],
        "admin": False,
    }
    (who,) = closed.seen
    assert who.claims["preferred_username"] == "ann"
    assert token not in f"{who!r} {who.claims}"


def test_without_a_sub_it_is_the_name(closed, issuer):
    found = ask(closed, issuer.sign(sub=None, preferred_username="ann")).json()
    assert (found["subject"], found["name"]) == ("preferred_username:ann", "ann")


@pytest.mark.parametrize("verified", [False, None, "false", "yes"])
def test_an_email_that_nobody_verified_is_left_out(closed, issuer, verified):
    token = issuer.sign(email="boss@example.com", email_verified=verified)
    assert ask(closed, token).json()["email"] is None


def test_scopes_of_an_issuer_that_calls_them_otherwise(closed, issuer):
    for given in ("a b", ["a", "b"]):
        assert ask(closed, issuer.sign(scp=given)).json()["scopes"] == ["a", "b"]


@pytest.mark.parametrize(
    ("claim", "claims", "roles"),
    [
        ("roles", {"roles": ["a", "b"]}, ["a", "b"]),
        ("roles", {"roles": "a b"}, ["a b"]),
        ("roles", {"roles": 7}, []),
        ("roles", {"roles": {"a": True}}, []),
        ("roles", {"roles": [["a"]]}, []),
        ("roles", {}, []),
        ("realm_access.roles", {"realm_access": {"roles": ["a"]}}, ["a"]),
        ("realm_access.roles", {"realm_access": ["roles"]}, []),
        ("realm_access.roles", {"realm_access": "roles"}, []),
        ("https://acme.example.com/roles", {"https://acme.example.com/roles": ["a"]}, ["a"]),
        ("a.b", {"a.b": ["whole"], "a": {"b": ["within"]}}, ["whole"]),
    ],
)  # fmt: skip
def test_where_the_roles_are(app_of, served, issuer, claim, claims, roles):
    app, _ = app_of(ME)
    with served(app, *issuer.words, "--oidc-roles-claim", claim) as http:
        assert ask(http, issuer.sign(**claims)).json()["roles"] == roles


def test_a_role_gets_in_and_another_makes_an_admin(
    app_of, served, issuer, said, caplog
):
    app, module = app_of(ME)
    words = "--oidc-roles", "user,editor", "--oidc-admin-roles", "boss"
    levels = "--log-levels", "kubed.http.requests=info"
    with served(app, *issuer.words, *words, *levels) as http:
        for roles in ([], ["other"], ["users"], ["USER"]):
            answer = ask(http, issuer.sign(roles=roles))
            assert answer.status_code == 403
            assert answer.json()["detail"] == "none of your roles gets in here"
            assert "www-authenticate" not in answer.headers
            assert (
                ask(http, issuer.sign(roles=roles), "/hello").json() == "hello nobody"
            )
            assert status(http, issuer.sign(roles=roles), "/nowhere") == 403
            assert status(http, issuer.sign(roles=roles), "/.well-known/x") == 404
        assert module.SEEN == []
        user, editor, boss = (
            issuer.sign(roles=[r]) for r in ("user", "editor", "boss")
        )
        assert ask(http, user).json()["admin"] is False
        assert ask(http, boss).json()["admin"] is True
        assert status(http, user, "/all", "DELETE") == 403
        assert status(http, editor, "/all", "DELETE") == 200
        assert status(http, boss, "/all", "DELETE") == 200
    assert said("it has no role (sub 'u-1')")
    assert not [each for each in caplog.records if each.levelname == "ERROR"]
    lines = [each for each in caplog.records if each.name == "kubed.http.requests"]
    assert (lines[0].getMessage(), lines[0].who) == ("GET /me 403", "u-1")


def test_no_role_makes_an_admin_unless_it_is_set(closed, issuer):
    token = issuer.sign(roles=["admin", "boss"], admin=True)
    assert ask(closed, token).json()["admin"] is False


def test_a_scope_is_needed_and_named(app_of, served, issuer, said):
    app, _ = app_of(ME)
    words = "--oidc-scopes", "acme read", "--oidc-admin-roles", "boss"
    with served(app, *issuer.words, *words) as http:
        for more in ({}, {"roles": ["boss"]}, {"scope": "acme"}, {"scope": "acmeread"}):
            answer = ask(http, issuer.sign(**more))
            assert answer.status_code == 403
            assert answer.headers["www-authenticate"] == (
                'Bearer error="insufficient_scope", scope="acme read"'
            )
            assert answer.json()["detail"].startswith("the token lacks the scope ")
        assert status(http, issuer.sign(scope="read x acme")) == 200
    assert said("it lacks a scope (sub 'u-1')")


# --- Both, and a header of its own ----------------------------------------------------


def test_a_token_and_an_issuer_can_both_be_on(app_of, served, issuer, said):
    app, _ = app_of(ME)
    with served(app, *issuer.words, "--auth-token", TOKEN) as http:
        issuer.down = True
        assert ask(http, TOKEN).json()["kind"] == "token"  # and nobody is asked
        assert issuer.asked == []
        issuer.down = False
        assert ask(http, issuer.sign()).json()["kind"] == "oidc"
        assert status(http, TOKEN + "x") == 401
        assert status(http, issuer.sign(key=rsa_key())) == 401
        two = [("authorization", f"Bearer {each}") for each in (TOKEN, issuer.sign())]
        assert http.get("/me", headers=two).status_code == 401
    assert said("sign-in") == ["sign-in: token, oidc"]
    assert len(said("was refused")) == 3


def test_a_token_still_gets_in_while_the_issuer_is_down(app_of, served, issuer):
    issuer.down = True
    app, _ = app_of(ME)
    with served(app, *issuer.words, "--auth-token", TOKEN) as http:
        assert status(http, issuer.sign()) == 503
        assert status(http, TOKEN) == 200


@pytest.fixture
def gated(app_of, served, issuer):
    app, _ = app_of(ME)
    words = "--oidc-header", "X-Gate-Jwt", "--auth-token", TOKEN
    with served(app, *issuer.words, *words) as http:
        yield http


def test_with_a_header_of_its_own_a_jwt_counts_there_alone(gated, issuer, said):
    good = issuer.sign()
    assert gated.get("/me", headers={"x-gate-jwt": good}).json()["subject"] == "u-1"
    assert status(gated, good) == 401
    assert said("a token was refused: it isn't the app's")
    assert ask(gated, TOKEN).json()["kind"] == "token"
    other = {"x-gate-jwt": good, "authorization": "Bearer of-another-app"}
    assert gated.get("/me", headers=other).json()["subject"] == "u-1"
    for bad in (TOKEN, f"Bearer {good}", "x", issuer.sign(key=rsa_key()), ""):
        assert gated.get("/me", headers={"x-gate-jwt": bad}).status_code == 401
    forged = [("x-gate-jwt", good), ("x-gate-jwt", issuer.sign(sub="u-2"))]
    assert gated.get("/me", headers=forged).status_code == 401
    assert said("more than one X-Gate-Jwt header")
    for name in ("x-forwarded-user", "x-gate-user", "x-gate-jwt-user"):
        assert gated.get("/me", headers={name: "admin"}).status_code == 401
    answer = gated.get("/me", headers={"x-gate-jwt": "x"})
    assert answer.headers["www-authenticate"] == "Bearer"  # no bearer token was sent


# --- The keys -------------------------------------------------------------------------


def _at_once(http, tokens):
    with ThreadPoolExecutor(25) as pool:
        return [*pool.map(lambda each: status(http, each), tokens)]


def test_a_new_key_is_looked_for_once_for_all_who_wait(closed, issuer, clock):
    assert status(closed, issuer.sign()) == 200
    clock.on += 31
    issuer.rotate()
    issuer.slow.clear()
    threading.Timer(0.3, issuer.slow.set).start()
    assert _at_once(closed, [issuer.sign()] * 50) == [200] * 50
    assert issuer.fetches == 2


def test_made_up_names_ask_once_in_half_a_minute(closed, issuer, clock):
    assert status(closed, issuer.sign()) == 200
    made_up = [issuer.sign(header={"kid": f"x{n}"}) for n in range(50)]
    assert _at_once(closed, made_up) == [401] * 50
    assert issuer.fetches == 1
    clock.on += 31
    assert _at_once(closed, made_up) == [401] * 50
    assert issuer.fetches == 2
    assert status(closed, issuer.sign()) == 200


def test_who_has_a_known_key_doesnt_wait_for_a_made_up_one(closed, issuer, clock):
    assert status(closed, issuer.sign()) == 200
    clock.on += 31
    issuer.slow.clear()
    with ThreadPoolExecutor(1) as pool:
        waits = pool.submit(status, closed, issuer.sign(header={"kid": "x"}))
        time.sleep(0.2)
        begun = time.monotonic()
        assert status(closed, issuer.sign()) == 200
        assert time.monotonic() - begun < 2
        assert not waits.done()
        issuer.slow.set()
        assert waits.result() == 401


def test_a_key_that_was_taken_back_stops_working(closed, issuer, clock):
    old = issuer.sign()
    assert status(closed, old) == 200
    issuer.rotate(retire=True)
    clock.on += 590
    assert status(closed, old) == 200
    clock.on += 11
    assert status(closed, old) == 401
    assert issuer.fetches == 2


def test_a_jwt_that_names_no_key_means_the_only_one(closed, issuer, clock):
    token = issuer.sign(header={"kid": None})
    assert status(closed, token) == 200
    issuer.rotate()
    clock.on += 601
    assert status(closed, token) == 401


def test_two_keys_of_one_name(closed, issuer):
    other = key_for("ES256")
    issuer.jwks = [
        as_jwk(rsa_key(), kid="k1"),
        as_jwk(other, "ES256", kid="k1"),
        as_jwk(issuer.keys["k1"], kid="k1"),
    ]
    assert status(closed, issuer.sign()) == 200
    assert status(closed, issuer.sign(key=other, algorithm="ES256")) == 200
    assert status(closed, issuer.sign(key=key_for("ES256"), algorithm="ES256")) == 401


def test_a_key_that_is_for_something_else_or_broken_is_left_out(closed, issuer):
    good = issuer._jwks()
    its = issuer.keys["k1"]
    issuer.jwks = [
        None, "x", 7, {}, {"kty": "RSA"}, {"kty": "RSA", "n": "!", "e": "AQAB"},
        {"kty": ["RSA"]}, as_jwk(its, kid="enc", use="enc"), as_jwk(its, kid=["k"]),
        as_jwk(its, kid="oaep", alg="RSA-OAEP"), as_jwk(its, kid="list", alg=["RS256"]),
        as_jwk(its, kid="ops", key_ops=["encrypt"]), as_jwk(its, kid="odd", key_ops=7),
        *good,
    ]  # fmt: skip
    assert status(closed, issuer.sign()) == 200
    for name in ("enc", "oaep", "ops", "list", "odd"):
        assert status(closed, issuer.sign(header={"kid": name})) == 401, name


@pytest.mark.parametrize(
    ("metadata", "says"),
    [
        ({"issuer": "https://evil.example.com"}, "are of 'https://evil.example.com'"),
        ({"issuer": None}, "are of None"),
        ({"jwks_uri": None}, "no jwks_uri that is an address"),
        ({"jwks_uri": "file:///etc/hosts"}, "no jwks_uri that is an address"),
        ({"jwks_uri": "data:application/json,{}"}, "no jwks_uri that is an address"),
        ({"jwks_uri": ["x"]}, "no jwks_uri that is an address"),
    ],
)
def test_metadata_that_cant_be_believed(closed, issuer, said, metadata, says):
    issuer.metadata = metadata
    assert status(closed, issuer.sign()) == 503
    (line,) = said("can't be had")
    assert says in line
    assert issuer.fetches == 0


def test_an_issuer_isnt_followed_elsewhere(closed, issuer, said, clock, tmp_path):
    its = json.dumps({"keys": issuer._jwks()})
    (tmp_path / "keys").write_text(its)
    about, certs = "/.well-known/openid-configuration", "/realms/main/certs"
    for path in (f"/realms/main{about}", certs):
        for to in (f"{issuer.origin}/other/certs", f"file://{tmp_path}/keys"):
            issuer.moved = {path: to}
            assert status(closed, issuer.sign()) == 503
            clock.on += 31
    assert "/other/certs" not in issuer.asked
    assert said("HTTP Error 302")
    issuer.moved = {}
    assert status(closed, issuer.sign()) == 200


def test_an_issuer_with_https_doesnt_say_http_for_its_keys(monkeypatch):
    about = {
        "issuer": "https://sso.example.com",
        "jwks_uri": "http://sso.example.com/k",
    }
    monkeypatch.setattr(keys_of, "_get", lambda url: about)
    with pytest.raises(ValueError, match=r"oidc\.jwks_uri can say another address"):
        keys_of._found_by("https://sso.example.com")


@pytest.mark.parametrize("path", ["", "/", "/realms/main", "/realms/main/"])
def test_an_issuer_is_what_it_calls_itself_with_its_slash(app_of, served, said, path):
    issuer = Issuer(path)
    issuer.metadata = {"jwks_uri": f"{issuer.origin}/certs"}
    app, _ = app_of(ME)
    try:
        with served(app, *issuer.words) as http:
            assert status(http, issuer.sign()) == 200
            where = f"{path.rstrip('/')}/.well-known/openid-configuration"
            assert issuer.asked == [where, "/certs"]
            other = issuer.url[:-1] if path.endswith("/") else f"{issuer.url}/"
            assert status(http, issuer.sign(iss=other)) == 401
        with served(app, "--oidc-issuer", other, "--oidc-audience", AUDIENCE) as http:
            assert status(http, issuer.sign()) == 503
        assert said("issuer isn't that")
    finally:
        issuer.close()


def test_where_the_keys_are_can_be_said(app_of, served, issuer):
    app, _ = app_of(ME)
    with served(
        app, *issuer.words, "--oidc-jwks-uri", f"{issuer.origin}/certs"
    ) as http:
        assert status(http, issuer.sign()) == 200
    assert issuer.asked == ["/certs"]


def test_an_issuer_that_is_down_is_a_503_and_one_line(
    closed, issuer, said, clock, caplog
):
    issuer.down = True
    token = issuer.sign()
    for _ in range(3):
        answer = ask(closed, token)
        assert answer.status_code == 503
        assert "www-authenticate" not in answer.headers
        assert issuer.url not in answer.text
        assert ask(closed, token, "/hello").json() == "hello nobody"
        assert closed.get("/me").status_code == 401  # who sends none isn't told
        for probe in ("/health", "/started", "/ready"):
            assert status(closed, token, probe) == 200
        clock.on += 31
    assert len(issuer.asked) == 3
    assert len(said("can't be had")) == 1
    worse = [each for each in caplog.records if each.levelname in ("ERROR", "WARNING")]
    assert [each.getMessage() for each in worse] == said("can't be had")
    issuer.down = False
    assert status(closed, token) == 200
    assert said("are there again")
    issuer.down = True
    clock.on += 601
    assert status(closed, token) == 200
    assert len(said("can't be had")) == 2


def test_keys_go_on_for_a_day_while_the_issuer_is_down(closed, issuer, clock):
    token = issuer.sign(exp=_now() + 300)
    assert status(closed, token) == 200
    issuer.down = True
    clock.on += 601
    assert status(closed, token) == 200
    assert status(closed, issuer.sign(header={"kid": "new"})) == 503
    clock.on += 86400 - 601 - 60
    assert status(closed, token) == 200
    clock.on += 61
    assert status(closed, token) == 503


def test_who_has_a_key_doesnt_wait_for_an_issuer_that_is_known_to_be_down(
    closed, issuer, clock
):
    token = issuer.sign()
    assert status(closed, token) == 200
    issuer.down = True
    clock.on += 601
    assert status(closed, token) == 200
    clock.on += 31
    issuer.slow.clear()
    begun = time.monotonic()
    assert status(closed, token) == 200
    assert time.monotonic() - begun < 2


def test_a_slow_issuer_is_given_up_and_doesnt_hold_the_stop(
    app_of, served, issuer, monkeypatch
):
    monkeypatch.setattr(keys_of, "_PATIENCE", 0.3)
    app, _ = app_of(ME)
    begun = time.monotonic()
    with served(app, *issuer.words) as http:
        issuer.slow.clear()
        assert status(http, issuer.sign()) == 503
    assert time.monotonic() - begun < 5


@pytest.mark.parametrize("keys", [[], "x", {"k": 1}, None, 7])
def test_an_answer_with_no_keys_is_as_none(closed, issuer, clock, keys):
    token = issuer.sign()
    assert status(closed, token) == 200
    issuer.jwks = [] if keys is None else keys
    clock.on += 601
    assert status(closed, token) == 200  # those that it has
    assert status(closed, issuer.sign(header={"kid": "x"})) == 503


def test_an_answer_that_is_too_long_is_none(closed, issuer, said):
    issuer.metadata = {"more": "x" * 1_100_000}
    assert status(closed, issuer.sign()) == 503
    assert said("the answer is too long")


async def test_an_app_that_somebody_serves_himself_takes_them_too(
    app_of, issuer, monkeypatch
):
    monkeypatch.setenv("OIDC_ISSUER", issuer.url)
    monkeypatch.setenv("OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("OIDC_ROLES", "user")
    app, module = app_of(ME)
    app._load_modules()
    transport = httpx2.ASGITransport(app=module.make_app(app.container))
    async with httpx2.AsyncClient(transport=transport) as http:
        for roles, code in {"user": 200, "other": 403}.items():
            sent = {"authorization": f"Bearer {issuer.sign(roles=roles)}"}
            answer = await http.get("http://localhost/me", headers=sent)
            assert answer.status_code == code


# --- The log, and what goes on --------------------------------------------------------


def test_no_jwt_is_in_the_log_at_any_level(app_of, served, issuer, caplog):
    app, _ = app_of(ME)
    good = issuer.sign(email="ann@example.com")
    tokens = [good, issuer.sign(key=rsa_key()), issuer.sign(exp=1), "opaque-token"]
    words = "--log-level", "DEBUG", "--oidc-scopes", "x", "--auth-token", TOKEN
    with served(app, *issuer.words, *words) as http:
        for token in (*tokens, TOKEN):
            status(http, token)
            status(http, token, "/hello")
        issuer.down = True
    from kubed.core.logs import setup

    ours = [e for e in caplog.records if not e.name.startswith(("httpx", "httpcore"))]
    assert {"kubed.http", "kubed.core"} <= {each.name for each in ours}
    for each in ours:
        text = f"{each.getMessage()} {vars(each)} {setup.LOGS.handler.format(each)}"
        for token in tokens:
            assert token not in text and token.split(".")[-1] not in text
        assert TOKEN not in text and "ann@example.com" not in text


def test_what_has_begun_goes_on_when_the_jwt_ends(app_of, served, issuer, monkeypatch):
    """It was checked when it was asked. The next request isn't taken."""
    from kubed.http.auth import issuer as its

    monkeypatch.setattr(its, "_SKEW", 0)
    app, _ = app_of(
        """
        import asyncio
        @api.get("/slow")
        async def slow(who: Principal, box: Container):
            async def parts():
                for _ in range(4):
                    yield (await box.get(Principal)).subject
                    await asyncio.sleep(0.5)
            return StreamingResponse(parts())
        """
    )
    with served(app, *issuer.words) as http:
        status(http, issuer.sign(), "/nowhere")  # it has the keys by now
        token = issuer.sign(exp=_now() + 2)
        assert ask(http, token, "/slow").text == "u-1" * 4
        time.sleep(0.5)
        assert status(http, token, "/slow") == 401
