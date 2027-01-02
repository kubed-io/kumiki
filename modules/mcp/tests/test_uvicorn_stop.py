"""The record of a stop, and the hook on the signal uvicorn handles."""

from __future__ import annotations

import asyncio
import signal

import pytest
import uvicorn

from kubed.mcp.serving.stop import Stop, stop_hook

pytestmark = pytest.mark.unit

WAIT = 15.0  # the longest any step waits before the test fails instead of hanging


async def test_the_hook_wakes_a_listen_on_the_signal_uvicorn_handles(
    monkeypatch,
) -> None:
    """uvicorn's own method is a stand-in: sse-starlette's, if it is installed over
    uvicorn's, would mark every SSE stream in the process as ending."""
    called: list[tuple] = []

    def handle_exit(self, sig, frame) -> None:
        called.append((self, sig, frame))

    monkeypatch.setattr(uvicorn.Server, "handle_exit", handle_exit)
    server = object.__new__(uvicorn.Server)
    with stop_hook() as stop:
        event = stop.event()
        assert not event.is_set()
        uvicorn.Server.handle_exit(server, signal.SIGTERM, None)
        assert stop.stopping and called == [(server, signal.SIGTERM, None)]
        await asyncio.wait_for(event.wait(), WAIT)
    assert uvicorn.Server.handle_exit is handle_exit


def test_a_stop_before_the_first_listen_starts_its_event_set() -> None:
    stop = Stop()
    stop.record()

    async def first() -> bool:
        return stop.event().is_set()

    assert asyncio.run(first()) is True


def test_the_hook_records_to_the_stop_it_is_given(monkeypatch) -> None:
    monkeypatch.setattr(uvicorn.Server, "handle_exit", lambda self, sig, frame: None)
    given = Stop()
    with stop_hook(given) as stop:
        assert stop is given
        uvicorn.Server.handle_exit(object.__new__(uvicorn.Server), signal.SIGTERM, None)
    assert given.stopping
