"""What is kept is built, held and closed in a task of its own (RULE-3, 5, 38, 39, 45)."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from inspect import Parameter, Signature
from typing import Any

import anyio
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
    async with asyncio.timeout(0.5):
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
    asked = asyncio.Event()

    async def loop() -> None:
        await asked.wait()
        seen.append(WHO.get())

    @asynccontextmanager
    async def factory():
        seen.append(WHO.get())
        running = asyncio.create_task(loop())
        yield A()
        await running

    c = container(A=factory) if lifetime == SINGLETON else with_session(factory)
    await asyncio.create_task(ask_as("alice", c, A))
    asked.set()
    await soon(c.aclose())
    assert seen == ["nobody", "nobody"]


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_it_is_built_and_closed_in_one_task_which_is_not_the_askers(lifetime):
    tasks: list[Any] = []

    @asynccontextmanager
    async def factory():
        tasks.append(asyncio.current_task())
        yield A()
        tasks.append(asyncio.current_task())

    c = container(A=factory) if lifetime == SINGLETON else with_session(factory)
    asker = asyncio.create_task(c.resolve(A))
    await asker
    await soon(c.aclose())
    built, closed = tasks
    assert built is closed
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


# -- closing (RULE-45)


def opened(log: list[str], name: str, made: Any, *, error: bool = False) -> Any:
    """A factory whose result says in ``log`` when it opens and closes."""

    @asynccontextmanager
    async def factory():
        log.append(f"{name} opened")
        yield made()
        log.append(f"{name} closed")
        if error:
            raise ConnectionError(name)

    return factory


async def test_what_is_built_closes_in_reverse_and_one_that_fails_keeps_none_open():
    log: list[str] = []
    c = container(A=opened(log, "a", A), B=opened(log, "b", B, error=True))
    c.register(C, Recipe(opened(log, "c", C), SINGLETON))
    for key in (A, B, C):
        await asyncio.create_task(c.resolve(key))
    log.clear()
    with pytest.raises(ConnectionError, match="b"):
        await soon(c.aclose())
    assert log == ["c closed", "b closed", "a closed"]


async def test_a_session_that_fails_to_close_keeps_no_other_open():
    closed: list[str] = []

    @asynccontextmanager
    async def factory(owner: Owner):
        yield A()
        closed.append(str(owner))
        if owner == "bob":
            raise ConnectionError("bob")

    c = with_session(factory)
    for who in ("alice", "bob", "carol"):
        await asyncio.create_task(ask_as(who, c, A))
    with pytest.raises(ConnectionError, match="bob"):
        await soon(c.aclose())
    assert closed == ["carol", "bob", "alice"]


async def test_what_holds_a_task_group_closes_from_any_task():
    ended = asyncio.Event()

    async def work() -> None:
        try:
            await anyio.sleep_forever()
        finally:
            ended.set()

    @asynccontextmanager
    async def factory():
        async with anyio.create_task_group() as group:
            group.start_soon(work)
            await asyncio.sleep(0)
            yield A()
            group.cancel_scope.cancel()

    c = container(A=factory)
    await asyncio.create_task(c.resolve(A))
    assert not ended.is_set()
    await soon(c.aclose())
    assert ended.is_set()


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_a_build_under_way_is_ended_by_the_close(lifetime):
    log: list[str] = []
    begun = asyncio.Event()

    @asynccontextmanager
    async def factory():
        log.append("opened")
        try:
            begun.set()
            await asyncio.Event().wait()
            yield A()
        finally:
            log.append("closed")

    c = container(A=factory) if lifetime == SINGLETON else with_session(factory)
    asker = asyncio.create_task(c.resolve(A))
    await soon(begun.wait())
    await soon(c.aclose())
    assert log == ["opened", "closed"]
    with pytest.raises(RuntimeError, match=r"A can't be built: the .* is closing"):
        await soon(asker)


async def test_a_build_that_goes_on_when_it_is_ended_is_closed_too():
    log: list[str] = []
    begun = asyncio.Event()

    @asynccontextmanager
    async def factory():
        begun.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            log.append("opened")
        try:
            yield A()
        finally:
            log.append("closed")

    c = container(A=factory)
    asker = asyncio.create_task(c.resolve(A))
    await soon(begun.wait())
    await soon(c.aclose())
    assert log == ["opened", "closed"]
    with pytest.raises(RuntimeError, match="is closing"):
        await soon(asker)


@pytest.mark.parametrize("lifetime", [SINGLETON, TRANSIENT])
async def test_what_is_asked_for_while_it_closes_is_refused(lifetime):
    log: list[str] = []
    told: list[str] = []

    @asynccontextmanager
    async def last(older: B):
        yield A()
        assert await c.resolve(B) is older  # still open, so still there
        try:
            await c.resolve(C)
        except RuntimeError as error:
            told.append(str(error))

    c = container(B=opened(log, "b", B), A=last)
    c.register(C, Recipe(opened(log, "c", C), lifetime))
    await c.resolve(A)
    await soon(c.aclose())
    assert told == ["C can't be built: the container is closing"]
    assert log == ["b opened", "b closed"]


async def test_what_has_closed_is_not_handed_out_while_the_rest_closes():
    log: list[str] = []
    told: list[str] = []

    @asynccontextmanager
    async def first():
        yield A()
        try:
            await c.resolve(B)
        except RuntimeError as error:
            told.append(str(error))

    c = container(A=first, B=opened(log, "b", B))
    await c.resolve(A)
    await c.resolve(B)
    await soon(c.aclose())
    assert told == ["B can't be built: the container is closing"]
    assert log == ["b opened", "b closed"]


async def test_the_next_use_after_a_close_builds_again():
    log: list[str] = []
    c = container(A=opened(log, "a", A))
    first = await c.resolve(A)
    await c.aclose()
    second = await soon(c.resolve(A))
    await c.aclose()
    assert first is not second
    assert log == ["a opened", "a closed"] * 2


async def test_an_asker_with_needs_from_before_the_close_builds_nothing_after_it():
    slow = Slow()
    c = container(A=slow, B=needing(B, a=A))
    asker = asyncio.create_task(c.resolve(B))
    await soon(slow.begun.wait())
    slow.go.set()
    await soon(c.building[A].ready)  # this task goes on before the asker does
    await soon(c.aclose())
    with pytest.raises(RuntimeError, match=r"B can't be built: .* is closing"):
        await soon(asker)
    assert B not in c.built


async def test_a_close_that_is_cancelled_still_closes_each_in_its_order():
    log: list[str] = []
    ending = asyncio.Event()

    def endless(name: str, made: Any) -> Any:
        @asynccontextmanager
        async def factory():
            yield made()
            log.append(name)
            ending.set()
            await asyncio.Event().wait()

        return factory

    c = container(A=endless("a", A), B=endless("b", B))
    await c.resolve(A)
    await c.resolve(B)

    async def cancel_when_ending(scope: anyio.CancelScope) -> None:
        await ending.wait()
        scope.cancel()

    with anyio.CancelScope() as scope:
        cancelling = asyncio.create_task(cancel_when_ending(scope))
        await soon(c.aclose())
    await cancelling
    assert log == ["b", "a"] and scope.cancelled_caught


async def test_an_error_in_what_is_held_is_raised_by_the_close():
    failed = asyncio.Event()

    async def fail() -> None:
        failed.set()
        raise ConnectionError("down")

    @asynccontextmanager
    async def factory():
        async with asyncio.TaskGroup() as group:
            group.create_task(fail())
            yield A()

    c = container(A=factory)
    first = await c.resolve(A)
    await soon(failed.wait())
    assert await c.resolve(A) is first
    with pytest.raises(ExceptionGroup) as raised:
        await soon(c.aclose())
    assert raised.group_contains(ConnectionError)


async def test_an_unused_session_is_not_ended_while_it_is_being_built():
    slow = Slow()
    c = with_session(slow, ttl=-1)  # unused as soon as it was asked for
    alice = asyncio.create_task(ask_as("alice", c, A))
    await soon(slow.begun.wait())
    bob = asyncio.create_task(ask_as("bob", c, A))
    slow.go.set()
    assert isinstance(await soon(alice), A) and isinstance(await soon(bob), A)


def test_what_ended_with_its_loop_is_built_again_on_the_next():
    log: list[str] = []
    c = container(A=opened(log, "a", A), B=needing(B, a=A))
    first = asyncio.run(c.resolve(B))

    async def again() -> Any:
        try:
            return await c.resolve(B)
        finally:
            await c.aclose()

    assert asyncio.run(again()) is not first
    assert log[-2:] == ["a opened", "a closed"]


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
