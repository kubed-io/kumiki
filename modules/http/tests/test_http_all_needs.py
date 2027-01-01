"""An endpoint that needs all of a type, beside one whose body looks the same."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Annotated, Any

import pytest
from fastapi import Body
from pydantic import BaseModel
from starlette.testclient import TestClient

from kubed.core import Container, Label
from kubed.core.registry import registry
from kubed.http import api, make_app

pytestmark = pytest.mark.unit


class Redis:
    def __init__(self, url: str) -> None:
        self.url = url


class Exporter(ABC):
    @abstractmethod
    def export(self) -> None: ...


class Card(BaseModel):
    title: str


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


def _body_of(http: TestClient, path: str) -> Any:
    there = http.get("/openapi.json").json()["paths"][path]["post"]
    return there.get("requestBody", {}).get("content")


def test_a_need_is_no_part_of_the_document_and_a_body_is():
    @api.post("/flush")
    async def flush(redis: dict[str, Redis], exporters: dict[str, Exporter]) -> Any:
        return [{name: each.url for name, each in redis.items()}, exporters]

    @api.post("/cards")
    async def cards(cards: dict[str, Card], counts: dict[str, int]) -> Any:
        return [cards, counts]

    box = Container()
    box.provide(Annotated[Redis, Label("jobs")], Redis("redis://example.com"))
    http = TestClient(make_app(box))
    assert http.post("/flush").json() == [{"jobs": "redis://example.com"}, {}]
    assert _body_of(http, "/flush") is None
    body = {"cards": {"a": {"title": "A"}}, "counts": {"a": 1}}
    assert http.post("/cards", json=body).json() == list(body.values())
    assert _body_of(http, "/cards")


class Desk:
    @api.get("/desk")
    def desk(self) -> str:
        """So that the classes in the container are looked through for methods."""
        return "a desk"


def test_body_says_that_it_is_of_the_request_though_there_is_one_here():
    @api.post("/cards")
    async def cards(cards: Annotated[dict[str, Card], Body()]) -> Any:
        return cards

    box = Container()
    box.provide(Desk, Desk())
    box.provide(Card, Card(title="of the app"))
    http = TestClient(make_app(box))
    body = {"a": {"title": "A"}}
    assert http.post("/cards", json=body).json() == body
