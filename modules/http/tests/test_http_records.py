"""Endpoints as the container has them: whose each is, and when they can't change."""

from __future__ import annotations

from typing import Annotated

import httpx2
import pytest

from kubed.core import Container, KubedError, Label
from kubed.core.registry import registry
from kubed.http import Endpoint, api, make_app

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


async def _from(path: str) -> str: ...


def test_what_the_app_moved_goes_before_a_modules_on_the_same_path():
    """As it does when both name the part of the path alike."""
    api.get("/a/{x}")(_from)
    api.get("/b/{y}")(_from)
    container = Container(app="acme")
    container.move(Endpoint, "GET /a/{x}", "GET /b/{x}")
    assert list(make_app(container).openapi()["paths"]) == ["/b/{x}"]


def test_an_endpoint_that_is_in_an_app_can_not_be_removed_any_more():
    api.get("/a/{path}")(_from)
    container = Container()
    make_app(container)
    with pytest.raises(
        KubedError, match=r"built already, from .*test_http_records\.py"
    ):
        container.remove(Endpoint, "GET /a/{path}")


async def test_a_label_that_nothing_has_is_not_read_from_the_request():
    @api.get("/motto")
    async def motto(motto: Annotated[bytes, Label("motto")]) -> bytes:
        return motto

    app = make_app(Container())
    assert "parameters" not in app.openapi()["paths"]["/motto"]["get"]
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://example.com"
    ) as http:
        answer = await http.get("/motto", params={"motto": "sent"})
    assert answer.status_code == 500
    assert "sent" not in answer.text
