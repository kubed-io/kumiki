"""``@worker(every=..., finish=False)``: a round that is left in the middle."""

from __future__ import annotations

import asyncio
import gc
import warnings
from time import monotonic
from typing import Annotated, Any

import pytest

from kubed.core import App, Label, Worker

SOURCE = """
import asyncio
from kubed.core import RoundEnded, hook, worker
SEEN = []

@worker(every=60, finish=False)
async def hangs():
    SEEN.append("begun")
    await asyncio.sleep(60)
    SEEN.append("never")

@worker(every=60)
async def finishes():
    SEEN.append("begun")
    await asyncio.sleep(0.2)
    SEEN.append("finished")

@hook(RoundEnded)
def ended(round: RoundEnded):
    SEEN.append(type(round.error).__name__)
"""


@pytest.mark.parametrize(
    ("name", "then"),
    [
        ("hangs", ["begun", "CancelledError"]),
        ("finishes", ["begun", "finished", "NoneType"]),
    ],
)
async def test_what_stopping_does_to_a_round(written, name, then):
    module = written.load("acme.main", SOURCE)
    app = App("acme", file="acme.main", autoload=False)
    loop: Any = await app.container.get(Annotated[Worker, Label(name)])
    await loop.start()
    while not module.SEEN:
        await asyncio.sleep(0.01)
    at = monotonic()
    await loop.stop()
    assert monotonic() - at < 5
    assert then == module.SEEN
    await loop.start()  # and it can begin again
    while len(module.SEEN) == len(then):
        await asyncio.sleep(0.01)
    await loop.stop()
    assert then * 2 == module.SEEN


async def test_an_app_that_is_collected_in_a_loop_leaves_no_warning():
    """As a test's is that is ``async`` itself."""
    app = App("acme", file="json", autoload=False)
    await asyncio.to_thread(app._the_runner().get_loop)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        del app
        gc.collect()
