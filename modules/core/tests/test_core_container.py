"""The container's helpers: unwrapping a factory, and naming a key."""

from __future__ import annotations

import functools
import threading

import pytest

from kubed.core import name_of
from kubed.core.registry.annotations import _globals_of

pytestmark = pytest.mark.unit


def test_a_wrapper_loop_is_an_error_not_a_hang() -> None:
    def g() -> None: ...

    loop = functools.partial(g)
    g.__wrapped__ = loop  # type: ignore[attr-defined]
    raised: list[BaseException] = []

    def run() -> None:
        try:
            _globals_of(loop)
        except BaseException as error:  # noqa: BLE001
            raised.append(error)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive(), "_globals_of never returned"
    assert len(raised) == 1
    assert isinstance(raised[0], ValueError)
    assert "wrapper loop when unwrapping" in str(raised[0])


def test_a_name_of_a_subscripted_key_names_its_argument():
    assert name_of(list[int]) == "list[int]"
