"""What is kept is built in a task of its own, and never closed (RULE-3, 5, 38, 39)."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from inspect import Parameter, Signature
from typing import Any

import pytest

from kubed.core import SESSION, SINGLETON, TRANSIENT, Container, Recipe

pytestmark = pytest.mark.unit

WHO: ContextVar[str] = ContextVar("who", default="nobody")


class A:
    pass


class B:
    pass


class C:
    pass


class D:
    pass


class Owner:
    """What the sessions here are kept by."""


def needing(made: Any, **needs: Any) -> Any:
    """A factory of ``made`` that needs ``needs``."""

    def factory(**given: Any) -> Any:
        return made()

    kind = Parameter.KEYWORD_ONLY
    factory.__signature__ = Signature(  # type: ignore[attr-defined]
        [Parameter(name, kind, annotation=key) for name, key in needs.items()]
    )
    return factory


def container(**recipes: Any) -> Container:
    """Singletons, each named by its key."""
    c = Container()
    for key, factory in recipes.items():
        c.register(globals()[key], Recipe(factory, SINGLETON))
    return c


def with_session(factory: Any, *, ttl: float = 60) -> Container:
    c = container()
    c.register(Owner, Recipe(lambda: WHO.get(), TRANSIENT))
    c.register(A, Recipe(factory, SESSION, by=Owner, ttl=ttl))
    return c


async def soon(awaitable: Any) -> Any:
    """``awaitable``, failing when it hangs."""
    async with asyncio.timeout(5):
        return await awaitable


async def ask_as(who: str, c: Container, key: Any) -> Any:
    WHO.set(who)
    return await c.resolve(key)


class Slow:
    """A factory that says when it has begun, and ends when it is told to."""

    def __init__(self, error: Exception | None = None) -> None:
        self.begun, self.go = asyncio.Event(), asyncio.Event()
        self.runs = 0
        self.error = error

    async def __call__(self) -> Any:
        self.runs += 1
        self.begun.set()
        await self.go.wait()
        if self.error is not None:
            raise self.error
        return A()


# -- a task of its own (RULE-38)


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_a_loop_it_starts_does_not_go_on_as_the_asker(lifetime):
    seen: list[str] = []
    asked, running = asyncio.Event(), []

    async def loop() -> None:
        await asked.wait()
        seen.append(WHO.get())

    async def factory() -> A:
        seen.append(WHO.get())
        running.append(asyncio.create_task(loop()))
        return A()

    c = container(A=factory) if lifetime == SINGLETON else with_session(factory)
    await asyncio.create_task(ask_as("alice", c, A))
    asked.set()
    await soon(running[0])
    assert seen == ["nobody", "nobody"]


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_it_is_built_in_a_task_which_is_not_the_askers(lifetime):
    tasks: list[Any] = []

    async def factory() -> A:
        tasks.append(asyncio.current_task())
        return A()

    c = container(A=factory) if lifetime == SINGLETON else with_session(factory)
    asker = asyncio.create_task(c.resolve(A))
    await asker
    (built,) = tasks
    assert built is not asker and built is not asyncio.current_task()


async def test_a_transient_stays_in_its_callers_task_and_context():
    seen: list[Any] = []
    c = Container()
    c.register(
        A,
        Recipe(lambda: seen.append((WHO.get(), asyncio.current_task())), TRANSIENT),
    )
    asker = asyncio.create_task(ask_as("alice", c, A))
    await asker
    assert seen == [("alice", asker)]


async def test_a_session_gets_the_value_it_is_kept_by_from_the_callers_context():
    def factory(owner: Owner) -> Any:
        return [owner]

    c = with_session(factory)
    assert await asyncio.create_task(ask_as("alice", c, A)) == ["alice"]
    assert await asyncio.create_task(ask_as("bob", c, A)) == ["bob"]


def test_build_now_keeps_nothing_of_the_askers_context():
    seen: list[str] = []
    c = container(A=lambda: seen.append(WHO.get()) or A())
    token = WHO.set("alice")
    try:
        c.build_now(needing(B, a=A))
    finally:
        WHO.reset(token)
    assert seen == ["nobody"]


# -- one build for everyone who asks (RULE-39)


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_an_asker_that_is_cancelled_does_not_end_the_build(lifetime):
    slow = Slow()
    c = container(A=slow) if lifetime == SINGLETON else with_session(slow)
    first = asyncio.create_task(c.resolve(A))
    await soon(slow.begun.wait())
    second = asyncio.create_task(c.resolve(A))
    first.cancel()
    await asyncio.wait([first])
    slow.go.set()
    assert isinstance(await soon(second), A)
    assert first.cancelled() and slow.runs == 1


async def test_a_build_goes_on_when_its_only_asker_times_out():
    slow = Slow()
    c = container(A=slow)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await c.resolve(A)
    slow.go.set()
    assert isinstance(await soon(c.resolve(A)), A)
    assert slow.runs == 1


async def test_everyone_who_waited_gets_the_builds_error_and_the_next_tries_again():
    slow = Slow(ConnectionError("down"))
    c = container(A=slow)
    askers = [asyncio.create_task(c.resolve(A)) for _ in range(5)]
    await soon(slow.begun.wait())
    slow.go.set()
    told = await soon(asyncio.gather(*askers, return_exceptions=True))
    assert [type(e) for e in told] == [ConnectionError] * 5 and slow.runs == 1
    assert A not in c.built
    slow.error = None
    assert isinstance(await soon(c.resolve(A)), A)
    assert slow.runs == 2


# -- loops between askers (RULE-3)


async def test_two_askers_for_a_loop_get_the_error_that_one_gets():
    c = container(
        A=needing(A, c=C, b=B),
        B=needing(B, d=D, a=A),
        C=_yielding(C),
        D=_yielding(D),
    )
    a, b = await soon(
        asyncio.gather(c.resolve(A), c.resolve(B), return_exceptions=True)
    )
    assert isinstance(a, TypeError) and isinstance(b, TypeError)
    assert str(a) == "A -> B -> A is a cycle"
    assert str(b) == "B -> A -> B is a cycle"


def _yielding(made: Any) -> Any:
    async def factory() -> Any:
        await asyncio.sleep(0)
        return made()

    return factory


async def test_every_asker_for_a_longer_loop_is_told_every_step():
    slow = Slow()
    c = container(
        A=needing(A, d=D, b=B),
        B=needing(B, d=D, c=C),
        C=needing(C, d=D, a=A),
        D=slow,
    )
    askers = [asyncio.create_task(c.resolve(key)) for key in (A, B, C)]
    await soon(slow.begun.wait())
    innocent = asyncio.create_task(c.resolve(D))
    slow.go.set()
    told = await soon(asyncio.gather(*askers, return_exceptions=True))
    assert [str(e) for e in told] == [
        "A -> B -> C -> A is a cycle",
        "B -> C -> A -> B is a cycle",
        "C -> A -> B -> C is a cycle",
    ]
    assert isinstance(await soon(innocent), A)


async def test_askers_that_share_needs_without_a_loop_are_not_refused():
    slow = Slow()
    c = container(
        A=slow, B=needing(B, a=A), C=needing(C, b=B, a=A), D=needing(D, c=C, b=B)
    )
    askers = [asyncio.create_task(c.resolve(key)) for key in (D, C, B, A, D)]
    await soon(slow.begun.wait())
    slow.go.set()
    d, _, _, a, again = await soon(asyncio.gather(*askers))
    assert isinstance(d, D) and d is again and isinstance(a, A) and slow.runs == 1


async def test_factories_that_ask_for_each_other_by_themselves_are_told_too():
    c = Container()

    def asking(wanted: Any) -> Any:
        async def factory() -> Any:
            await asyncio.sleep(0)
            return await c.resolve(wanted)

        return factory

    for key, wanted in ((A, B), (B, C)):
        c.register(key, Recipe(asking(wanted), SINGLETON))
    c.register(C, Recipe(needing(C, d=D), SINGLETON))
    c.register(D, Recipe(asking(A), SINGLETON))
    told = await soon(
        asyncio.gather(c.resolve(A), c.resolve(B), return_exceptions=True)
    )
    assert all(isinstance(e, TypeError) for e in told)
    assert len(told) == 2
    steps = str(told[0]).removesuffix(" is a cycle").split(" -> ")
    assert steps[0] == steps[-1] and sorted(steps[1:]) == ["A", "B", "C", "D"]


# -- what the container doesn't do


@pytest.mark.parametrize("how", [{}, {"by": Owner, "ttl": 60}])
def test_what_is_shared_returns_and_does_not_yield(how):
    async def factory():
        yield A()

    for each in (factory, asynccontextmanager(factory)):
        recipe = Recipe(each, SESSION if how else SINGLETON, **how)
        with pytest.raises(TypeError, match="Return it, and close it in a command"):
            Container().register(A, recipe)
    Container().register(A, Recipe(asynccontextmanager(factory), TRANSIENT))


async def test_what_can_be_entered_is_handed_out_as_it_is():
    """Who made it says whether that has to be."""
    seen: list[str] = []

    class Sdk:
        async def __aenter__(self) -> Any:
            seen.append("entered")
            return self

        async def __aexit__(self, *_: object) -> None:
            seen.append("left")

    c = Container()
    c.register(Sdk, Recipe(Sdk, SINGLETON))
    assert isinstance(await c.resolve(Sdk), Sdk) and seen == []
    c = Container()
    c.register(Sdk, Recipe(Sdk, TRANSIENT))
    with pytest.raises(TypeError, match=r"opened for one call.*container\.in_call\(\)"):
        await c.resolve(Sdk)
    async with c.in_call():
        await c.resolve(Sdk)
    assert seen == ["entered", "left"]


async def test_what_is_forgotten_is_made_anew():
    c = container(A=A, B=needing(B, a=A))
    first, b = await c.resolve(A), await c.resolve(B)
    assert c.forget(first) and not c.forget(first)
    assert await c.resolve(A) is not first
    assert await c.resolve(B) is b


async def test_an_unused_session_is_not_ended_while_it_is_being_built():
    slow = Slow()
    c = with_session(slow, ttl=-1)  # unused as soon as it was asked for
    alice = asyncio.create_task(ask_as("alice", c, A))
    await soon(slow.begun.wait())
    bob = asyncio.create_task(ask_as("bob", c, A))
    slow.go.set()
    assert isinstance(await soon(alice), A) and isinstance(await soon(bob), A)


# -- one of each, with no event loop (RULE-5)


def test_two_threads_build_one_singleton():
    made: list[Any] = []
    begun, go = threading.Event(), threading.Event()

    def factory() -> Any:
        made.append(A())
        begun.set()
        go.wait(0.2)  # long enough for the second thread to come in, when it can
        return made[-1]

    c = container(A=factory)
    got: list[Any] = []

    def ask() -> None:
        c.build_now(_taking(got))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    threads[0].start()
    assert begun.wait(1)
    threads[1].start()
    threads[1].join(0.05)
    go.set()
    for thread in threads:
        thread.join(1)
    assert len(made) == 1 and got[0] is got[1] is c.built[A]


def _taking(got: list[Any]) -> Any:
    def take(a: A) -> None:
        got.append(a)

    return take


def test_two_threads_that_need_each_others_are_both_told():
    c = container(A=needing(A, c=C, b=B), B=needing(B, d=D, a=A))
    both = threading.Barrier(2, timeout=1)
    c.register(C, Recipe(lambda: both.wait(), SINGLETON))
    c.register(D, Recipe(lambda: both.wait(), SINGLETON))
    told: list[str] = []

    def ask(key: Any) -> None:
        try:
            c.build_now(needing(object, wanted=key))
        except TypeError as error:
            told.append(str(error))

    threads = [threading.Thread(target=ask, args=(key,), daemon=True) for key in (A, B)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(1)
    assert sorted(told) == ["A -> B -> A is a cycle", "B -> A -> B is a cycle"]


async def test_a_thread_and_a_resolve_get_one_singleton():
    begun, go = threading.Event(), threading.Event()

    def factory() -> Any:
        if threading.current_thread() is not threading.main_thread():
            begun.set()
            go.wait(1)
        return A()

    c = container(A=factory)
    got: list[Any] = []
    thread = asyncio.create_task(asyncio.to_thread(c.build_now, _taking(got)))
    await asyncio.to_thread(begun.wait, 1)
    resolved = await soon(c.resolve(A))
    go.set()
    await soon(thread)
    assert got == [resolved]
