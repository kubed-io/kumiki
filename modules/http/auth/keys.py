"""``Keys``: with what an issuer signs, asked of itself and kept for a while."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPHandler,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
)

import jwt

from ..serving.foreign import is_local
from .settings import is_url
from .sign_in import CantTell

log = logging.getLogger("kubed.http")

# Each has a public key. The list is ours and never what a JWT or a key says (RFC 8725).
ALGORITHMS = (
    *("RS256", "RS384", "RS512", "PS256", "PS384", "PS512"),
    *("ES256", "ES384", "ES512", "EdDSA"),
)

FRESH = 600.0  # seconds after which they are asked for again
FLOOR = 30.0  # and the least between two times
STALE = 86400.0  # for so long they count while the issuer is down
_PATIENCE = 5.0  # for a connection, for each part of an answer, and for all its parts
_MOST = 1_000_000  # bytes of an answer

Key = dict[str, jwt.PyJWK]  # by the algorithm that it is for


class Keys:
    """Many that wait for a key wait for one request, and a made-up name asks nothing of
    the issuer before ``FLOOR`` is over."""

    def __init__(self, issuer: str, uri: str | None) -> None:
        self.issuer, self.uri = issuer, uri
        self.keys: list[tuple[str | None, Key]] = []
        self.got = self.tried = float("-inf")
        self.asking: asyncio.Task[None] | None = None
        self.down = False

    async def named(self, name: str | None) -> list[Key]:
        """Those that the issuer calls ``name``. Of several kinds there can be one each.
        A JWT that names none means the only one there is."""
        found = self._named(name)
        if found and self._age() < FRESH:
            return found
        busy = self.asking is not None and not self.asking.done()
        if not busy and monotonic() - self.tried >= FLOOR:
            self.tried, busy = monotonic(), True
            self.asking = asyncio.create_task(self._ask())
        # Who has a key, and knows that there is no answer, doesn't wait for none again.
        goes_on = found and self.down and self._age() < STALE
        if busy and self.asking is not None and not goes_on:
            await asyncio.shield(self.asking)
        if self._age() < STALE and (found := self._named(name)):
            return found
        if self.down:
            raise CantTell("who signed this can't be checked now")
        return []

    def _named(self, name: str | None) -> list[Key]:
        if name is None:
            return [key for _, key in self.keys] if len(self.keys) == 1 else []
        return [key for its, key in self.keys if its == name]

    def _age(self) -> float:
        return monotonic() - self.got

    async def _ask(self) -> None:
        try:
            uri = self.uri or await asyncio.to_thread(_found_by, self.issuer)
            self.keys = _usable(await asyncio.to_thread(_get, uri))
        except Exception as error:  # noqa: BLE001 - whatever it is, there are no keys
            if not self.down:
                said = "the keys of %s can't be had: %s: %s"
                log.error(said, self.issuer, type(error).__name__, error)
            self.down = True
            return
        self.got = monotonic()
        if self.down:
            log.info("the keys of %s are there again", self.issuer)
        self.down = False


def _found_by(issuer: str) -> str:
    """Where the keys are, by the metadata of OpenID Connect. Those have to be of this
    issuer, letter by letter, or one could speak for another."""
    about = _get(f"{issuer.removesuffix('/')}/.well-known/openid-configuration")
    if (its := about.get("issuer")) != issuer:
        raise ValueError(
            f"its metadata are of {its!r:.200}, and oidc.issuer isn't that"
        )
    uri = about.get("jwks_uri")
    if not is_url(uri):
        raise ValueError("its metadata have no jwks_uri that is an address")
    if issuer.startswith("https:") and is_plain(uri):
        raise ValueError(
            "its metadata say http for the keys, where anybody on the way could put in "
            "his own. oidc.jwks_uri can say another address"
        )
    return uri


def is_plain(url: str) -> bool:
    """Whether what is asked there can be changed on the way."""
    return url.startswith("http:") and not is_local(urlsplit(url).netloc)


def _opener() -> OpenerDirector:
    """urllib's own follows a redirect, to a file or to FTP too. What an issuer is sent
    on to isn't the issuer."""
    made = OpenerDirector()
    for each in (ProxyHandler, HTTPHandler, HTTPSHandler):
        made.add_handler(each())
    for each in (HTTPDefaultErrorHandler, HTTPErrorProcessor):
        made.add_handler(each())
    return made


def _get(url: str) -> dict[str, Any]:
    """In a thread. A slow issuer costs one of those, and for no longer than this."""
    headers = {"Accept": "application/json", "User-Agent": "kubed-http"}
    data, until = b"", monotonic() + _PATIENCE
    with _opener().open(Request(url, headers=headers), timeout=_PATIENCE) as answer:
        while part := answer.read1(65536):
            data += part
            if len(data) > _MOST:
                raise ValueError("the answer is too long")
            if monotonic() > until:
                raise TimeoutError("the answer takes too long")
    found = json.loads(data)
    if not isinstance(found, dict):
        raise ValueError("the answer is no JSON object")
    return found


def _usable(found: dict[str, Any]) -> list[tuple[str | None, Key]]:
    keys = []
    for each in found["keys"]:
        try:
            if key := _checks(each):
                keys.append((each.get("kid"), key))
        except (TypeError, AttributeError):
            continue  # it is no key at all, and the others still are
    if not keys:
        raise ValueError("there is no key that can check a signature")
    return keys


def _checks(given: dict[str, Any]) -> Key:
    """What a key can check. One that says its algorithm is for that alone, and one that
    doesn't is for all that its kind has."""
    its = given.get("alg")
    signs = given.get("use", "sig") == "sig"
    if not signs or "verify" not in given.get("key_ops", ["verify"]):
        return {}
    key: Key = {}
    for algorithm in ALGORITHMS:
        if its in (None, algorithm):
            with suppress(jwt.PyJWTError, ValueError):  # of another kind, or broken
                key[algorithm] = jwt.PyJWK(given, algorithm)
    return key
