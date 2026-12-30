"""The probes: what each part answers, and the access lines they leave out."""

from __future__ import annotations

import logging

import pytest

from kubed.http import Probes, Readiness, quiet_probes

pytestmark = pytest.mark.unit


class Backend:
    name = "backend"

    def health(self, section):
        return {"url": section}

    async def ready(self, section):
        return Readiness(status="degraded", detail="slow")


def _probes(live: bool = True) -> Probes:
    return Probes(
        [(Backend(), "https://backend.example.com")],
        name="t",
        version="1.2.3",
        live=lambda: live,
        config=lambda: {"connections": ["env://"], "failed": {}},
        ready_timeout=5,
        ready_ttl=2,
    )


def test_health_reports_each_part_and_the_config() -> None:
    assert _probes().report() == {
        "status": "ok",
        "name": "t",
        "version": "1.2.3",
        "components": {"backend": {"url": "https://backend.example.com"}},
        "config": {"connections": ["env://"], "failed": {}},
    }


async def test_ready_asks_each_part_once_live() -> None:
    assert await _probes(live=False).readiness() == (
        503,
        {"status": "failed", "components": {}},
    )
    assert await _probes().readiness() == (
        200,
        {
            "status": "degraded",
            "components": {"backend": {"status": "degraded", "detail": "slow"}},
        },
    )


def test_the_probes_log_no_access_line() -> None:
    quiet_probes()
    quiet_probes()
    access = logging.getLogger("uvicorn.access")
    assert len([f for f in access.filters if type(f).__name__ == "_ProbeFilter"]) == 1

    def record(path: str) -> logging.LogRecord:
        return logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", path, "1.1", 200),
            None,
        )

    assert not access.filter(record("/ready?x=1"))
    assert not access.filter(record("/started"))
    assert not access.filter(record("/health"))
    assert access.filter(record("/flows/a"))
