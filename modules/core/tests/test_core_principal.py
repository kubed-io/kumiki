"""Who asks: ``Principal`` and ``acting_as`` (SIGN-8, SIGN-27, SIGN-29, SIGN-30)."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest

from kubed.core import App, Container, Principal, acting_as
from kubed.core.errors import Miswired
from kubed.core.principal import ANONYMOUS, NOBODY

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio
from kubed.core import *
from kubed.core import App
SEEN = []
"""
ANN = Principal("oidc", "ann", email="ann@example.com", roles={"editor"})
BOB = Principal("oidc", "bob")


@pytest.fixture
def make(written):
    def made(source, name="acme"):
        module = written.load(f"{name}_app.main", HEAD + source)
        return App(name, file=f"{name}_app.main", autoload=False), module

    return made


# --- What it is -----------------------------------------------------------------------


def test_it_cant_be_changed_and_says_nothing_of_a_person_in_its_repr():
    claims = {"email": "ann@example.com", "secret": "x"}
    ann = dataclasses.replace(ANN, claims=claims)
    claims["sub"] = "bob"
    assert "sub" not in ann.claims
    with pytest.raises(dataclasses.FrozenInstanceError):
        ann.admin = True  # type: ignore[misc]
    with pytest.raises(TypeError):
        ann.claims["sub"] = "bob"  # type: ignore[index]
    assert "example.com" not in repr(ann)
    assert "secret" not in repr(ann)
    assert ann == ANN and hash(ann) == hash(ANN)
    assert ann.roles == frozenset({"editor"})


def test_roles_are_several():
    with pytest.raises(TypeError, match="roles are several"):
        Principal("key", "ann", roles="editor")  # type: ignore[arg-type]


def test_nobody_is_no_admin():
    assert (ANONYMOUS.admin, NOBODY.admin, NOBODY.roles) == (True, False, frozenset())


def test_only_a_principal_acts():
    with pytest.raises(TypeError, match="is no Principal"), acting_as("ann"):  # type: ignore[arg-type]
        pass


# --- Who gets which -------------------------------------------------------------------


def test_a_command_a_worker_and_its_hooks_are_the_app_itself(make, capsys):
    app, module = make(
        """
@command
def me(who: Principal) -> str: return f"{who.kind} {who.admin}"
@worker(every=60)
async def go(who: Principal, run: Run):
    SEEN.append(who)
    run.stop()
@command
async def work(workers: Workers):
    with acting_as(Principal("oidc", "ann")):  # as a request that starts it
        await workers.start("go")
    await workers.run()
@hook("worker:*:before")
def before_it(who: Principal): SEEN.append(who)
"""
    )
    assert app.run("me") == 0
    assert capsys.readouterr().out == "anonymous True\n"
    assert app.run("work") == 0
    assert module.SEEN == [ANONYMOUS, ANONYMOUS]


async def test_a_test_says_who_asks(make):
    app, module = make("async def me(who: Principal): return who.subject")
    call = app.container.call
    assert await call(module.me) == "anonymous"
    with acting_as(ANN) as who:
        assert who is ANN
        assert await call(module.me) == "ann"
        with acting_as(BOB):
            assert await call(module.me) == "bob"
        assert await call(module.me) == "ann"
    assert await call(module.me) == "anonymous"


async def test_another_one_within_a_call_gets_nothing_of_the_first(make):
    """What lives for one call is built once in it, and can have who asks in it."""
    app, module = make(
        """
@provide(lifetime=TRANSIENT)
class Desk:
    def __init__(self, who: Principal): self.who = who
    async def __aenter__(self): return self
    async def __aexit__(self, *error): SEEN.append(self.who.subject)
async def desk(desk: Desk): return desk
"""
    )
    box = app.container
    async with box.in_call():
        its = await box.call(module.desk)
        with acting_as(ANN):
            anns = await box.call(module.desk)
            assert await box.call(module.desk) is anns
            with acting_as(ANN):  # the same one goes on with what there is
                assert await box.call(module.desk) is anns
        assert await box.call(module.desk) is its
        assert (its.who, anns.who) == (ANONYMOUS, ANN)
        assert module.SEEN == []
    assert module.SEEN == ["ann", "anonymous"]  # closed with the call


async def test_one_with_other_claims_is_another_one(make):
    app, module = make("async def me(who: Principal): return who.claims.get('dept')")
    with acting_as(ANN), acting_as(dataclasses.replace(ANN, claims={"dept": "x"})):
        assert await app.container.call(module.me) == "x"


async def test_what_is_shared_keeps_nobody(make):
    app, _ = make(
        """
class Diary:
    def __init__(self, who: Principal): ...
@service
class Registered:
    def __init__(self, who: Principal): ...
"""
    )
    import acme_app.main as module

    for kind in (module.Diary, module.Registered):
        with acting_as(ANN), pytest.raises(Miswired, match="longer lifetime"):
            await app.container.get(kind)


async def test_each_of_many_at_once_is_itself(make):
    app, module = make(
        """
async def me(who: Principal, box: Container):
    await asyncio.sleep(0.001)
    def aside(): return current()
    return who.subject, (await box.get(Principal)).subject, await asyncio.to_thread(aside)
from kubed.core.principal import current
"""
    )

    async def ask(number):
        with acting_as(Principal("key", str(number))):
            async with app.container.in_call():
                first, second, third = await app.container.call(module.me)
        return {first, second, third.subject} == {str(number)}

    assert all(await asyncio.gather(*map(ask, range(200))))


async def test_a_loop_of_something_shared_is_nobody_in_particular(make):
    """It is built in a task of its own (RULE-38), and so works as the app itself."""
    app, module = make(
        """
from kubed.core.principal import current
@provide
class Poller:
    def __init__(self): self.who = current()
"""
    )
    with acting_as(ANN):
        assert (await app.container.get(module.Poller)).who is ANONYMOUS


async def test_an_app_can_give_one_of_its_own(make):
    app, module = make(
        """
@provide(lifetime=TRANSIENT)
def who() -> Principal: return Principal("mine", "me")
async def me(who: Principal): return who.subject
"""
    )
    assert await app.container.call(module.me) == "me"


async def test_a_container_alone_has_it():
    assert await Container().get(Principal) is ANONYMOUS
