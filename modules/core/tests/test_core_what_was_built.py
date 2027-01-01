"""What an edge can tell of an error: what was being built for everybody."""

from __future__ import annotations

import pytest

from kubed.core import SESSION, SINGLETON, Container, KubedError, Recipe

pytestmark = pytest.mark.unit


class Shared: ...


@pytest.mark.parametrize("kind", [KubedError, ValueError])
async def test_an_error_says_what_was_built_when_that_is_shared(kind):
    def fails():
        raise kind("x")

    container = Container()
    container.provide(str, "bob")
    container.register(Shared, Recipe(fails, SINGLETON))
    with pytest.raises(kind) as failed:
        await container.get(Shared)
    assert failed.value.building == "Shared"

    container.register(Shared, Recipe(fails, SESSION, by=str))
    with pytest.raises(kind) as failed:
        await container.get(Shared)
    assert getattr(failed.value, "building", None) is None
