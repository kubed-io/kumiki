"""An error that extends the base was foreseen, and any other is a bug."""

from __future__ import annotations

import asyncio
import copy
import pickle
from dataclasses import dataclass

import pytest

from kubed.core import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    Conflict,
    Container,
    Denied,
    Invalid,
    KubedError,
    NotFound,
    Recipe,
    SetupError,
    Unavailable,
    known,
)
from kubed.core.errors import BrokenExtension, Missing, Miswired, TooLate

pytestmark = pytest.mark.unit


class RouterGone(Unavailable):
    code = "router_gone"

    def __init__(self, host: str, *, port: int) -> None:
        super().__init__(f"{host} doesn't answer", detail=f"{host}:{port}")
        self.port = port


class NoSuchKey(NotFound, KeyError): ...


class Careless(Invalid):
    def __init__(self, a: int, b: int) -> None:  # and no super().__init__
        self.a = a


# -- the error itself ------------------------------------------------------------------


def test_a_kind_is_caught_by_its_class_and_inherits_its_code():
    class Mine(Conflict): ...

    assert issubclass(RouterGone, Unavailable)
    assert (Mine.code, RouterGone.code, KubedError.code) == (
        "conflict",
        "router_gone",
        "error",
    )
    codes = [
        k.code for k in (Invalid, NotFound, Conflict, Denied, Unavailable, SetupError)
    ]
    assert len(set(codes)) == 6


def test_it_says_its_message_and_never_its_detail():
    error = RouterGone("router", port=443)
    assert str(error) == "router doesn't answer"
    assert error.detail == "router:443"
    assert str(NoSuchKey("no key 'a'")) == "no key 'a'"  # a KeyError would quote it
    assert str(NotFound()) == "NotFound"
    assert Careless(1, 2).detail is None


@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
@pytest.mark.parametrize(
    "error",
    [
        RouterGone("router", port=443),
        NoSuchKey("no key"),
        Careless(1, 2),
        Missing("gone", detail="here"),
        BrokenExtension("no"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_it_is_copied_whole_and_goes_to_another_process(error, protocol):
    error.building = "Client"
    error.add_note("a note")
    for each in (copy.copy(error), pickle.loads(pickle.dumps(error, protocol))):
        assert type(each) is type(error)
        assert (str(each), each.args, vars(each)) == (
            str(error),
            error.args,
            vars(error),
        )


def test_the_cores_own_are_still_the_builtins_that_they_were():
    for ours, builtin in {
        Missing: LookupError,
        Miswired: TypeError,
        TooLate: RuntimeError,
        BrokenExtension: ImportError,
    }.items():
        assert issubclass(ours, SetupError)
        assert issubclass(ours, builtin)


# -- known, or a bug -------------------------------------------------------------------


def test_a_group_is_known_when_all_of_it_is():
    one, two = NotFound("one"), Denied("two")
    inner = ExceptionGroup("inner", [two])
    assert known(one) == [one]
    assert known(ExceptionGroup("all", [one, inner])) == [one, two]
    assert known(ExceptionGroup("mixed", [one, ValueError()])) == []
    cancelled = BaseExceptionGroup("mixed", [one, asyncio.CancelledError()])
    assert known(cancelled) == []
    assert known(ValueError()) == []


# -- while something is built ----------------------------------------------------------


class Client: ...


class Service:
    def __init__(self, client: Client) -> None: ...


def failing(error: Exception, lifetime: str = SINGLETON, **options) -> Container:
    def client() -> Client:
        raise error

    container = Container()
    container.register(Client, Recipe(client, lifetime, **options))
    container.register(Service, Recipe(Service, SINGLETON))
    return container


async def test_it_says_what_was_being_built_and_is_still_itself():
    container = failing(NotFound("no secret"))
    with pytest.raises(NotFound, match="no secret") as raised:
        await container.resolve(Service)
    assert raised.value.building == "Client"


async def test_every_asker_gets_the_one_error_and_it_says_it_once():
    error = OSError("refused")
    container = failing(error)
    told = await asyncio.gather(
        *(container.resolve(Service) for _ in range(3)), return_exceptions=True
    )
    assert told == [error] * 3
    with pytest.raises(OSError):  # and it is tried again
        await container.resolve(Client)
    assert error.__notes__ == ["While building Client"]


async def test_one_in_a_group_says_it_too():
    error = NotFound("no secret")
    with pytest.raises(ExceptionGroup):
        await failing(ExceptionGroup("both", [error])).resolve(Client)
    assert error.building == "Client"


async def test_what_can_be_one_requesters_is_not_called_shared():
    error = Denied("not yours")
    container = failing(error, SESSION, by=str)
    container.provide(str, "someone")
    async with container.in_call():
        with pytest.raises(Denied):
            await container.resolve(Client)
    assert error.building is None
    assert error.__notes__ == ["While building Client"]

    error = Denied("not yours")
    with pytest.raises(Denied):
        await failing(error, TRANSIENT).resolve(Client)
    assert error.building is None


def test_it_says_it_without_a_loop_too():
    error = NotFound("no secret")

    def wants(client: Client) -> None: ...

    with pytest.raises(NotFound):
        failing(error).build_now(wants)
    assert error.building == "Client"


async def test_one_that_takes_no_note_is_still_the_error():
    @dataclass(frozen=True)
    class Frozen(Exception):
        why: str

    with pytest.raises(Frozen):
        await failing(Frozen("so")).resolve(Client)


async def test_what_fails_while_it_opens_was_being_built_and_while_it_closes_not():
    from contextlib import asynccontextmanager

    from kubed.core import TRANSIENT

    @asynccontextmanager
    async def opened():
        yield Client()
        raise NotFound("close")

    def fails() -> Client:
        raise NotFound("open")

    for when, made in (("open", fails), ("close", opened)):
        container = Container()
        lifetime = TRANSIENT if when == "close" else SINGLETON
        container.register(Client, Recipe(made, lifetime))
        with pytest.raises(NotFound, match=when) as raised:
            async with container.in_call():
                await container.resolve(Client)
        assert raised.value.building == ("Client" if when == "open" else None)
