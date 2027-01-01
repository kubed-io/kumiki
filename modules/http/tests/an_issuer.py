"""An issuer for tests, on this machine: it signs, rotates its keys, goes down and is
slow when it is told to, and signs in whoever comes with PKCE.

It speaks HTTP, since what is tested asks for the keys itself.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from jwt.algorithms import get_default_algorithms

AUDIENCE = "acme"


def rsa_key(size: int = 2048) -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=size)


def key_for(algorithm: str) -> Any:
    if algorithm.startswith("ES"):
        curves = {"ES256": ec.SECP256R1, "ES384": ec.SECP384R1, "ES512": ec.SECP521R1}
        return ec.generate_private_key(curves[algorithm]())
    return ed25519.Ed25519PrivateKey.generate() if algorithm == "EdDSA" else rsa_key()


def as_jwk(key: Any, algorithm: str = "RS256", **more: Any) -> dict[str, Any]:
    found = get_default_algorithms()[algorithm].to_jwk(key.public_key())
    return json.loads(found) | more


def signed(claims: Any, key: Any, algorithm: str, header: dict[str, Any]) -> str:
    """Whatever it is, which PyJWT would not write."""
    parts = (
        json.dumps(each).encode() for each in ({"alg": algorithm} | header, claims)
    )
    text = b".".join(base64.urlsafe_b64encode(each).rstrip(b"=") for each in parts)
    with_it = get_default_algorithms()[algorithm]
    signature = with_it.sign(text, with_it.prepare_key(key))
    return f"{text.decode()}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


class Issuer:
    def __init__(self, path: str = "/realms/main") -> None:
        self.keys: dict[str, Any] = {"k1": rsa_key()}
        self.jwks: list[Any] | None = None  # in the place of those
        self.metadata: dict[str, Any] = {}  # over what it says of itself
        self.asked: list[str] = []
        self.moved: dict[str, str] = {}  # from a path to where it redirects
        self.down = False
        self.slow = threading.Event()  # while it is cleared, each answer waits
        self.slow.set()
        self.signed_in: list[dict[str, str]] = []  # what a client asked for
        self._codes: dict[str, dict[str, str]] = {}
        self.grants: dict[str, Any] = {}  # claims for who signs in by the page
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        serve = {"poll_interval": 0.01}
        threading.Thread(
            target=self._server.serve_forever, kwargs=serve, daemon=True
        ).start()
        self.origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.url = f"{self.origin}{path}"

    @property
    def fetches(self) -> int:
        return sum(each.endswith("/certs") for each in self.asked)

    @property
    def words(self) -> list[str]:
        return ["--oidc-issuer", self.url, "--oidc-audience", AUDIENCE]

    def rotate(self, *, retire: bool = False) -> str:
        """A new key, which signs from now on."""
        name = f"k{len(self.keys) + 1}"
        self.keys = {**({} if retire else self.keys), name: rsa_key()}
        return name

    def sign(
        self,
        *,
        key: Any = None,
        algorithm: str = "RS256",
        header: dict[str, Any] | None = None,
        **claims: Any,
    ) -> str:
        """A JWT that is good but for what is given. A claim or a part of the header
        that is None is left out."""
        name, own = [*self.keys.items()][-1]
        now = int(time.time())
        its = {"iss": self.url, "aud": AUDIENCE, "sub": "u-1", "exp": now + 300}
        its = {k: v for k, v in (its | claims).items() if v is not None}
        head = {"kid": name, "typ": "JWT"} | (header or {})
        head = {k: v for k, v in head.items() if v is not None}
        return signed(its, key or own, algorithm, head)

    def close(self) -> None:
        self.slow.set()
        self._server.shutdown()
        self._server.server_close()

    def _about(self) -> dict[str, Any]:
        return {
            "issuer": self.url,
            "jwks_uri": f"{self.url}/certs",
            "authorization_endpoint": f"{self.url}/auth",
            "token_endpoint": f"{self.url}/token",
            "registration_endpoint": f"{self.url}/register",
            "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"],
        } | self.metadata

    def _jwks(self) -> list[Any]:
        if self.jwks is not None:
            return self.jwks
        return [as_jwk(each, kid=k, use="sig") for k, each in self.keys.items()]

    def _auth(self, query: dict[str, str]) -> str:
        self.signed_in.append(query)
        self._codes[code := secrets.token_hex(8)] = query
        back = urlencode({"code": code, "state": query["state"]})
        return f"{query['redirect_uri']}?{back}"

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        query = self._codes.pop(form["code"])
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        found = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert found == query["code_challenge"]
        its = {"aud": form["resource"], "scope": query.get("scope", "")} | self.grants
        return {"access_token": self.sign(**its), "token_type": "Bearer"}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path, query = self._path()
                if path in issuer.moved:
                    self._to(issuer.moved[path])
                elif path.endswith("/.well-known/openid-configuration"):
                    self._say(issuer._about())
                elif path.endswith("/certs"):
                    self._say({"keys": issuer._jwks()})
                elif path.endswith("/auth"):
                    self._to(issuer._auth(query))
                else:
                    self._say({}, 404)

            def do_POST(self) -> None:
                path, _ = self._path()
                sent = self.rfile.read(int(self.headers["content-length"])).decode()
                if path.endswith("/register"):
                    self._say({**json.loads(sent), "client_id": "c-1"}, 201)
                else:
                    self._say(issuer._token(_flat(sent)))

            def _path(self) -> tuple[str, dict[str, str]]:
                parts = urlsplit(self.path)
                issuer.asked.append(parts.path)
                issuer.slow.wait(20)
                return parts.path, _flat(parts.query)

            def _to(self, url: str) -> None:
                self._say({}, 302, location=url)

            def _say(self, what: Any, status: int = 200, **headers: str) -> None:
                body = json.dumps(what).encode()
                self.send_response(503 if issuer.down else status)
                for name, each in headers.items():
                    self.send_header(name, each)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        return Handler


def _flat(query: str) -> dict[str, str]:
    return {name: each[0] for name, each in parse_qs(query).items()}


@pytest.fixture(name="issuer")
def issuer_fixture() -> Iterator[Issuer]:
    """Import it into a file of tests to have ``issuer``."""
    found = Issuer()
    yield found
    found.close()
