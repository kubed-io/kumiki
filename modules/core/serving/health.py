"""Asking several things at once whether they are well, each with the same time."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from time import monotonic
from typing import Any, NamedTuple

from ..container.limit import held
from ..errors import Unavailable


class Health(NamedTuple):
    """How something is. ``well`` is None when nothing says how to ask it."""

    well: bool | None
    error: BaseException | None = None
    seconds: float = 0.0


class NoAnswer(Unavailable, TimeoutError):
    """It had the time to answer, and didn't."""


async def all_answer(
    asks: dict[str, Callable[[], Any]],
    within: float,
    left: dict[asyncio.Task[Health], str],
) -> dict[str, Health]:
    """Calls all of ``asks`` at once, and gives what each said by its name.

    One that goes on after it was told to end is in ``left``, and isn't asked again
    before it has: whoever asks every few seconds would pile them up.
    """
    still = set(left.values())
    answers = {
        name: Health(False, NoAnswer(f"{name} still hasn't answered the last time"))
        for name in asks
        if name in still
    }
    asked = {
        asyncio.create_task(_ask(ask)): name
        for name, ask in asks.items()
        if name not in still
    }
    if not asked:
        return answers
    try:
        await asyncio.wait(asked, timeout=within)
    finally:
        late = [task for task in asked if not task.done()]
        for task in late:
            task.cancel()
            left[task] = asked[task]  # also so that it isn't collected before
            task.add_done_callback(left.pop)
    for task, name in asked.items():
        if task in late:
            error = NoAnswer(f"{name} didn't answer within {within:g} seconds")
            answers[name] = Health(False, error, within)
        elif task.cancelled():
            answers[name] = Health(False, RuntimeError(f"{name} was cancelled"))
        else:
            answers[name] = task.result()
    return answers


async def _ask(ask: Callable[[], Any]) -> Health:
    began = monotonic()

    async def answer() -> Any:
        said = ask()
        return await said if inspect.isawaitable(said) else said

    error: BaseException | None
    try:
        said, error = await held(answer())
    except Exception as failed:  # noqa: BLE001 - it is the answer
        said, error = None, failed
    if error is None and said is False:
        error = Unavailable("it says that it isn't well")
    return Health(error is None, error, monotonic() - began)
