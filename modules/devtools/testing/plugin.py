"""What pytest loads in every suite that has ``kubed-devtools`` installed. So nothing
here imports more than pytest has."""

from __future__ import annotations

import functools
import inspect
import os
import sys
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from .tested import Testing

# What whoever runs the tests had set, before any conftest.py set something too.
_THEIRS = dict(os.environ)


@pytest.fixture
def testing(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Testing]:
    """An app for this test, with its modules loaded:

        async def test_it(testing):
            app = testing(App("shop", file="shop.main"), {Router: FakeRouter()})
            shop = await app.get(Shop)
            assert await app.call("check") == "all is well"

        def test_its_exit_code(testing):
            assert testing(App("shop", file="shop.main")).run("check") == 0

    Make the ``App`` in the test. It knows nothing of whoever runs the tests: not their
    env vars, their config file or the arguments of pytest. What a test or a conftest.py
    sets does count. What the test started and left is stopped after it, and the log is
    put back.
    """
    import asyncio
    from contextlib import AsyncExitStack

    from .tested import Testing, put_back

    monkeypatch.setattr(sys, "argv", sys.argv[:1])
    found = Testing(_THEIRS, monkeypatch, request.addfinalizer)
    if inspect.iscoroutinefunction(test := getattr(request.node, "obj", None)):
        # Its loop has ended by the time that a fixture does, and which plugin has made
        # that loop is no matter here.
        @functools.wraps(test)
        async def and_its_end(*args: Any, **given: Any) -> None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pytest.fail('an app is for asyncio: have anyio_backend give "asyncio"')
            try:
                await test(*args, **given)
            finally:
                async with AsyncExitStack() as ends:
                    for each in found.tested:
                        ends.push_async_callback(each.stop)

        monkeypatch.setattr(request.node, "obj", and_its_end)
    with put_back():
        yield found
