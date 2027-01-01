"""A hook that is there only while something is so."""

from __future__ import annotations

import pytest

from kubed.core import Container

pytestmark = pytest.mark.unit


class Opening: ...


async def test_it_is_called_while_that_is_true_and_is_not_there_else():
    container, called, on = Container(), [], []
    container.hook(Opening, lambda: called.append("always"))
    container.hook(Opening, lambda: called.append("when"), when=lambda: bool(on))
    await container.tell(Opening())
    assert called == ["always"]
    on.append(1)
    await container.tell(Opening())
    assert called == ["always", "always", "when"]


async def test_whoever_asks_whether_there_is_one_is_told():
    container, on = Container(), []
    container.hook(Opening, lambda: None, when=lambda: bool(on))
    assert container.hooks.next(Opening(), (), {}) is None
    on.append(1)
    assert container.hooks.next(Opening(), (), {}) is not None
