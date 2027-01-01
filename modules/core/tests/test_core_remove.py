"""An app takes away or renames what others register, and nobody brings it back."""

from __future__ import annotations

import asyncio
import importlib
import subprocess
import sys
from typing import Annotated

import pytest
from entrypoint_dists import dist

from kubed.core import (
    SESSION,
    SINGLETON,
    TRANSIENT,
    App,
    Command,
    Container,
    Group,
    Implementations,
    Label,
    Recipe,
    Server,
    move,
    name_of,
    remove,
)
from kubed.core.errors import Missing, Miswired, TooLate

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
from typing import Annotated
from kubed.core import (
    Command, Container, Label, KubedModule, command, commands, move, provide, remove, wrap,
)
from acme_sdk import A, B, BUILT, Client, Owner
"""
SDK = """
from typing import Annotated
from kubed.core import Label
BUILT = []
class Client:
    def __init__(self, of): self.of = of; BUILT.append(of)
class Owner:
    def __init__(self, client): self.client = client
A = Annotated[Client, Label("a")]
B = Annotated[Client, Label("b")]
class Base: ...
"""


def gives(of: str, kind: str = "Client", name: str = "client") -> str:
    return f"@provide\ndef {name}() -> {kind}: return Client('{of}')\n"


PLUG = "class Plug(KubedModule): ...\n" + gives("plug")
AB = (
    "class Plug(KubedModule): ...\n"
    + gives("a", "A", "a")
    + gives("b", "B", "b")
    + "@provide\ndef owner(client: Client | None) -> Owner: return Owner(client)\n"
)


@pytest.fixture
def sdk(written):
    return written.load("acme_sdk", SDK)


@pytest.fixture
def load(written, sdk):
    return lambda name, *sources: written.load(name, HEAD + "\n".join(sources))


@pytest.fixture
def make(load):
    """An app whose file has ``source``, with these modules loaded after it."""

    def make(source: str = "", name: str = "acme", **modules: str) -> App:
        load(f"{name}.main", source)
        app = App(name, file=f"{name}.main", autoload=False)
        for each, its in modules.items():
            app.load(load(each, its).Plug)
        return app

    return make


async def of(app: App, *key: object) -> str:
    return (await app.container.get(*key)).of


# -- remove ----------------------------------------------------------------------------


async def test_a_module_that_comes_later_does_not_bring_it_back(make, sdk):
    app = make("remove(Client)", plug=PLUG)
    with pytest.raises(Missing) as failed:
        await app.container.get(sdk.Client)
    said = str(failed.value)
    assert "the app removed it, in acme.main (" in said and "main.py:8)" in said
    assert "It was plug.client (" in said
    assert "isn't loaded" not in said
    assert not app.container.knows(sdk.Client)
    assert sdk.BUILT == []


async def test_a_need_that_may_be_none_gets_none_and_another_is_told(make, sdk):
    app = make("remove(Client)", plug=PLUG)

    def may(client: sdk.Client | None): return client  # fmt: skip

    def must(client: sdk.Client): return client  # fmt: skip

    may.__annotations__["client"] = sdk.Client | None
    must.__annotations__["client"] = sdk.Client
    assert await app.container.call(may) is None
    with pytest.raises(TypeError, match=r"needs 'client'.*the app removed it"):
        await app.container.call(must)
    with pytest.raises(TypeError, match="the app removed it"):
        app.container.build_now(must)


async def test_of_a_label_only_that_one_goes(make, sdk):
    app = make("remove(Client, 'a')", plug=AB)
    assert app.container.names(sdk.Client) == ["b"]
    assert await of(app, sdk.Client) == "b"  # the default, among what is left
    with pytest.raises(Missing, match=r"labels are 'b': the app removed it.*plug.a"):
        await of(app, sdk.Client, "a")
    assert await app.container.resolve(sdk.A | None) is None


@pytest.mark.parametrize("where", ["app", "container"])
async def test_what_the_app_registers_itself_counts(make, sdk, where):
    app = make("remove(Client)\n" + gives("app") * (where == "app"), plug=PLUG)
    if where == "container":
        app.container.provide(sdk.Client, sdk.Client("container"))
    assert await of(app, sdk.Client) == where


async def test_on_the_container_the_apps_own_goes_too_and_what_comes_after_counts(
    make, sdk
):
    app = make(gives("app"), plug=PLUG)
    app.container.remove(sdk.Client)
    with pytest.raises(Missing, match="the app removed it, in test_core_remove"):
        await of(app, sdk.Client)
    app.container.remove(sdk.Client)  # twice is once
    app.container.register(sdk.Client, Recipe(lambda: sdk.Client("own"), SINGLETON))
    app.container.remove(sdk.Client)
    assert not app.container.knows(sdk.Client)
    app.container.provide(sdk.Client, sdk.Client("last"))
    assert await of(app, sdk.Client) == "last"


async def test_the_type_alone_does_not_become_another_one_unasked(make, sdk):
    """The one that is left may be somebody else's account."""
    app = make("remove(Client)", plug=PLUG + gives("a", "A", "a"))
    assert app.container.names(sdk.Client) == ["a"]
    with pytest.raises(Missing, match=r"alone.*'a'.*set_default.*the app removed it"):
        await of(app, sdk.Client)
    assert await app.container.resolve(sdk.Client | None) is None
    app.container.set_default(sdk.Client, "a")
    assert await of(app, sdk.Client) == "a"


async def test_what_was_never_there_can_be_removed(make, sdk):
    app = make("remove(Client, 'c')\nremove(Client)", plug=AB)
    assert app.container.names(sdk.Client) == ["a", "b"]
    with pytest.raises(Missing, match="the app removed it"):
        await of(app, sdk.Client, "c")
    with pytest.raises(Missing, match="could be any of several"):
        await of(app, sdk.Client)


async def test_a_default_that_was_removed(make, sdk):
    app = make(
        "remove(Client, 'a')",
        plug=AB + gives("c", "Annotated[Client, Label('c')]", "c"),
    )
    app.container.set_default(sdk.Client, "a")
    with pytest.raises(
        Missing, match="several and none has 'a': the labels are 'b', 'c'"
    ):
        await of(app, sdk.Client)


async def test_a_class_of_the_apps_own_is_not_built_by_itself_then(make, sdk):
    source = "class Own: ...\nclass Other:\n    def __init__(self, own: Own): ...\n"
    app = make(source, plug=PLUG)
    main = importlib.import_module("acme.main")
    await app.container.get(main.Other)
    two = make(source + "remove(Own)", name="two", plug2=PLUG)
    main = importlib.import_module("two.main")
    for kind in (main.Own, main.Other):
        with pytest.raises(Missing, match=r"the app removed it, in two.main"):
            await two.container.get(kind)


async def test_what_it_was_registered_as_is_gone_and_so_is_its_class(
    make, written, sdk
):
    app = make(
        "from acme_sdk import Base\nremove(Base)",
        plug="""
from kubed.core import Host, traits
from acme_sdk import Base
class Pasta:
    def __init__(self, of: Host[Base]): self.of = of
@provide(symbol=Base)
@traits(Pasta)
class Spaghetti(Base): ...
@provide
@traits(Pasta)
class Penne: ...
class Plug(KubedModule): ...
""",
    )
    plug = importlib.import_module("plug")
    assert [type(e.of).__name__ for e in await app.container.having(plug.Pasta)] == [
        "Penne"
    ]
    with pytest.raises(Missing, match="the app removed it"):
        await app.container.resolve(plug.Spaghetti, (), plug.Plug)


async def test_two_apps_in_one_process(make, sdk):
    one = make("remove(Client)", plug=PLUG)
    two = make(name="other")
    two.load(importlib.import_module("plug").Plug)
    assert await of(two, sdk.Client) == "plug"
    assert not one.container.knows(sdk.Client)
    three = make(name="third")
    three.load(importlib.import_module("plug").Plug)
    three.container.remove(sdk.Client)
    assert not three.container.knows(sdk.Client)
    assert two.container.knows(sdk.Client)


async def test_an_override_goes_before_everything(make, sdk):
    app = make("remove(Client)", plug=PLUG)
    app.container.overrides[sdk.Client] = "fake"
    assert await app.container.get(sdk.Client) == "fake"


async def test_what_wraps_it_has_nothing_to_wrap(make, sdk):
    source = "remove(Client)\n@wrap\ndef w(client: Client) -> Client: return client\n"
    app = make(source, plug=PLUG)
    with pytest.raises(Missing, match=r"removed it.*There is nothing to wrap for acme"):
        await of(app, sdk.Client)


# -- a module's ------------------------------------------------------------------------


async def test_a_modules_counts_for_other_modules_and_never_for_the_app(make, sdk):
    first = "remove(Client)\n" + PLUG.replace("'plug'", "'first'")
    app = make(first=first, second=PLUG)
    assert await of(app, sdk.Client) == "first"  # and not two, so it takes its place
    app = make(gives("app"), name="two", third="remove(Client)\n" + PLUG)
    assert await of(app, sdk.Client) == "app"
    app = make(name="four", fourth="remove(Client)\nclass Plug(KubedModule): ...")
    app.load(importlib.import_module("second").Plug)
    with pytest.raises(Missing, match="a module removed it, in fourth"):
        await of(app, sdk.Client)


@pytest.mark.parametrize("fails", [False, True])
async def test_a_module_does_it_while_it_is_loaded(make, load, sdk, fails):
    app = make(plug=PLUG)
    app.container.provide(sdk.A, "the app's")
    other = load(
        "other",
        "class Plug(KubedModule):\n    def on_load(self):\n"
        "        self.container.remove(Client)\n"
        "        self.container.remove(Client, 'a')\n" + "        1 / 0\n" * fails,
    )
    if fails:
        with pytest.raises(ZeroDivisionError):
            app.load(other.Plug)
    else:
        app.load(other.Plug)
    assert await app.container.get(sdk.Client, "a") == "the app's"
    if fails:
        assert await of(app, sdk.Client) == "plug"
    else:
        with pytest.raises(Missing, match="a module removed it, in other"):
            await of(app, sdk.Client)


async def test_a_module_moves_nothing_to_where_the_app_has_its_own(make, sdk):
    app = make(
        gives("app", "B"),
        plug=PLUG + "move(Client, 'a', 'b')",
        more=AB.replace("@provide\ndef b()", "def b()"),
    )
    assert await of(app, sdk.Client, "b") == "app"
    assert await of(app, sdk.Client, "a") == "a"


# -- move ------------------------------------------------------------------------------


async def test_it_is_the_very_same_thing_by_both_labels(make, sdk):
    app = make("move(Client, 'a', 'main')", plug=AB)
    assert sorted(app.container.names(sdk.Client)) == ["b", "main"]
    old = await app.container.get(sdk.Client, "a")
    assert await app.container.get(sdk.Client, "main") is old
    assert old.of == "a"
    assert sdk.BUILT == ["a"]


async def test_a_chain_and_a_swap(make, sdk):
    app = make("move(Client, 'a', 'x')\nmove(Client, 'x', 'c')", plug=AB)
    one = [await app.container.get(sdk.Client, each) for each in ("a", "x", "c")]
    assert len({id(each) for each in one}) == 1
    assert sorted(app.container.names(sdk.Client)) == ["b", "c"]
    swap = "move(Client, 'a', 'x')\nmove(Client, 'b', 'a')\nmove(Client, 'x', 'b')"
    app = make(swap, name="two")
    app.load(importlib.import_module("plug").Plug)
    assert await of(app, sdk.Client, "a") == "b"
    assert await of(app, sdk.Client, "b") == "a"
    app = make(name="three")
    app.load(importlib.import_module("plug").Plug)
    app.container.move(sdk.Client, "a", "c")
    app.container.remove(sdk.Client, "c")
    for label in "ac":
        with pytest.raises(Missing, match="the app removed it"):
            await of(app, sdk.Client, label)


async def test_from_no_label_the_type_alone_still_stands_for_it(make, sdk):
    app = make("move(Client, None, 'theirs')", plug=PLUG + gives("a", "A", "a"))
    assert await of(app, sdk.Client) == "plug"
    assert await of(app, sdk.Client, "theirs") == "plug"
    app = make("move(Client, None, 'theirs')\n" + gives("app"), name="two")
    app.load(importlib.import_module("plug").Plug)
    assert await of(app, sdk.Client) == "app"  # it has the place now
    assert await of(app, sdk.Client, "theirs") == "plug"
    app = make("move(Client, None, 'theirs')", name="three")
    app.load(importlib.import_module("plug").Plug)
    app.container.set_default(sdk.Client, "a")
    assert await of(app, sdk.Client) == "a"


async def test_to_no_label_is_what_the_type_alone_stands_for(make, sdk):
    app = make("move(Client, 'b', None)", plug=AB)
    assert await of(app, sdk.Client) == "b"
    assert await of(app, sdk.Client, "b") == "b"
    assert app.container.names(sdk.Client) == ["a"]
    assert sdk.BUILT == ["b"]


async def test_a_default_goes_along(make, sdk):
    app = make("move(Client, 'a', 'main')", plug=AB)
    for label in ("a", "main"):
        app.container.set_default(sdk.Client, label)
        assert await of(app, sdk.Client) == "a"
    with pytest.raises(TooLate):
        app.container.set_default(sdk.Client, "b")


async def test_a_label_that_is_taken(make, sdk):
    app = make("move(Client, 'a', 'b')", plug=AB)
    assert await of(app, sdk.Client, "b") == "a"  # as what the app registers there
    assert app.container.names(sdk.Client) == ["b"]
    app = make("move(Client, 'a', 'b')\n" + gives("app", "B"), name="two")
    app.load(importlib.import_module("plug").Plug)
    with pytest.raises(Missing, match=r"the app has more than one.*moved there in two"):
        await of(app, sdk.Client, "b")
    app = make(name="three")
    app.load(importlib.import_module("plug").Plug)
    app.container.provide(sdk.B, sdk.Client("own"))
    app.container.move(sdk.Client, "a", "b")
    assert await of(app, sdk.Client, "b") == "a"


async def test_the_containers_own_is_moved(sdk):
    c = Container()
    c.provide(sdk.A, "value")
    c.register(sdk.B, Recipe(lambda: sdk.Client("b"), SINGLETON))
    c.move(sdk.Client, "a", "x")
    c.move(sdk.Client, "b", None)
    assert c.names(sdk.Client) == ["x"]
    assert await c.get(sdk.Client, "a") == "value" == await c.get(sdk.Client, "x")
    assert await c.get(sdk.Client, "b") is await c.get(sdk.Client)
    c.provide(sdk.A, "new")  # the old label is free
    assert await c.get(sdk.Client, "a") == "new"
    assert await c.get(sdk.Client, "x") == "value"


async def test_a_move_of_nothing_is_told_to_whoever_asks(make, sdk):
    app = make("move(Client, 'z', 'y')", plug=AB)
    with pytest.raises(
        Missing, match=r"'z' is moved there in acme\.main.*there is none"
    ):
        await of(app, sdk.Client, "y")


async def test_what_wraps_the_old_one_wraps_it_still(make, sdk):
    source = "move(Client, 'a', 'main')"
    wrapped = AB + ("@wrap\ndef w(client: A) -> A: return Client(f'w({client.of})')\n")
    app = make(source, plug=wrapped)
    assert await of(app, sdk.Client, "main") == "w(a)"
    assert await app.container.get(sdk.Client, "a") is await app.container.get(
        sdk.Client, "main"
    )


@pytest.mark.parametrize(
    ("what", "error"),
    [
        (lambda on: on.move(Container, "a", "a"), ValueError),
        (lambda on: on.move(Container, None, None), ValueError),
        (lambda on: on.move("serve", "a", "b"), TypeError),
        (lambda on: on.remove("serve"), TypeError),
        (lambda on: on.move(Annotated[Container, Label("a")], "a", "b"), TypeError),
    ],
)
def test_what_makes_no_sense_is_refused(what, error):
    with pytest.raises(error):
        what(Container())


def test_in_a_function_it_is_for_the_container():
    with pytest.raises(TypeError, match=r"use container\.remove"):
        remove(Container)
    with pytest.raises(TypeError, match=r"use container\.move"):
        move(Container, "a", "b")


# -- too late --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "how", ["remove a", "move a c", "move b a", "move a", "remove"]
)
@pytest.mark.parametrize("lifetime", [SINGLETON, TRANSIENT])
async def test_what_is_built_stays_as_it_is(sdk, how, lifetime):
    c = Container()
    for key in (sdk.A, sdk.B, sdk.Client):
        c.register(key, Recipe(lambda key=key: sdk.Client(name_of(key)), lifetime))
    await c.get(sdk.Client, "a")
    await c.get(sdk.Client)
    what, *labels = how.split()
    labels += [None] * (what == "move" and len(labels) == 1)
    with pytest.raises(TooLate, match="is built already"):
        getattr(c, what)(sdk.Client, *labels)
    assert c.names(sdk.Client) == ["a", "b"]
    assert (await c.get(sdk.Client, "a")).of == "Client labelled 'a'"
    c.move(sdk.Client, "b", "z")  # which nobody has
    c.remove(sdk.Client, "z")
    assert c.names(sdk.Client) == ["a"]
    await c.aclose()
    c.remove(sdk.Client, "a")
    assert c.names(sdk.Client) == []


@pytest.mark.parametrize("lifetime", [SINGLETON, SESSION])
async def test_what_is_being_built_stays_as_it_is(sdk, lifetime):
    go = asyncio.Event()

    async def slow() -> sdk.Client:
        await go.wait()
        return sdk.Client("slow")

    c = Container()
    c.provide(int, 1)
    how = {"by": int} if lifetime == SESSION else {}
    c.register(sdk.A, Recipe(slow, lifetime, **how))
    asking = asyncio.create_task(c.get(sdk.Client, "a"))
    await asyncio.sleep(0.01)
    for change in (c.remove, lambda *of: c.move(*of, "b")):
        with pytest.raises(TooLate, match="is being built"):
            change(sdk.Client, "a")
    go.set()
    assert (await asking).of == "slow"
    with pytest.raises(TooLate, match="is built already"):
        c.remove(sdk.Client, "a")
    await c.aclose()


async def test_one_that_changes_what_the_type_alone_stood_for(make, sdk):
    app = make(plug=AB)
    app.container.set_default(sdk.Client, "a")
    assert await of(app, sdk.Client) == "a"
    with pytest.raises(TooLate, match="Client is built already"):
        app.container.move(sdk.Client, "b", None)


LATE = [("move(Client, 'a', 'c')", "moved"), ("remove(Client, 'a')", "removed")]


@pytest.mark.parametrize(("what", "did"), LATE)
async def test_a_file_of_the_app_that_comes_late(make, load, sdk, what, did):
    app = make(plug=AB)
    await app.container.get(sdk.Client, "a")
    load("acme.late", what)
    said = rf"'a' is built already.*the app {did} it, in acme\.late"
    with pytest.raises(TooLate, match=said):
        await app.container.get(sdk.Client, "a")
    assert await of(app, sdk.Client, "b") == "b"
    await app.container.aclose()  # and from here on it is as the file says
    assert "a" not in app.container.names(sdk.Client)


@pytest.mark.parametrize("where", ["file", "on_load"])
@pytest.mark.parametrize(("what", "did"), LATE)
async def test_a_module_that_comes_late_breaks_nobody(
    make, load, sdk, caplog, what, did, where
):
    """What is in use goes on, and that is said once. The next app has it otherwise."""
    source = f"class Plug(KubedModule): ...\n{what}"
    if where == "on_load":
        source = (
            f"class Plug(KubedModule):\n    def on_load(self): self.container.{what}"
        )
    app = make(plug=AB)
    app.container.set_default(sdk.Client, "a")
    a = await app.container.get(sdk.Client)
    late = load("late", source)
    app.load(late.Plug)
    for key in (sdk.A, sdk.Client, sdk.A):
        assert await app.container.resolve(key) is a
    if did == "moved":
        assert await app.container.get(sdk.Client, "c") is a
    (said,) = [r.getMessage() for r in caplog.records if r.name == "kubed.core"]
    assert "Client labelled 'a' goes on as what was built from plug.a (" in said
    assert f"a module {did} it, in late (" in said
    other = make(name="other")
    for each in (importlib.import_module("plug"), late):
        other.load(each.Plug)
    assert "a" not in other.container.names(sdk.Client)
    assert sdk.BUILT == ["a"]


async def test_a_module_that_changes_what_the_type_alone_stood_for(
    make, load, sdk, caplog
):
    app = make(plug=AB)
    app.container.set_default(sdk.Client, "b")
    assert await of(app, sdk.Client) == "b"
    app.load(load("late", "class Plug(KubedModule): ...\nmove(Client, 'a', None)").Plug)
    assert await of(app, sdk.Client) == "b"
    assert "Client goes on" in caplog.text and "moves another one there" in caplog.text
    assert sdk.BUILT == ["b"]


async def test_a_reload_is_not_twice(make, written, sdk):
    app = make("remove(Client)", plug=PLUG)
    main = importlib.import_module("acme.main")
    written.write("acme.main", HEAD)
    importlib.reload(main)
    assert await of(app, sdk.Client) == "plug"


async def test_a_session_is_moved(sdk):
    c = Container()
    c.provide(int, 1)
    c.register(sdk.A, Recipe(lambda: sdk.Client("s"), SESSION, by=int))
    c.move(sdk.Client, "a", "b")
    assert await c.get(sdk.Client, "a") is await c.get(sdk.Client, "b")
    c = Container()
    c.register(sdk.A, Recipe(lambda: sdk.Client("t"), TRANSIENT))
    c.move(sdk.Client, "a", "b")
    async with c.in_call():
        assert await c.get(sdk.Client, "a") is await c.get(sdk.Client, "b")


async def test_a_class_that_nothing_registers_and_that_is_built(make, sdk):
    app = make("class Own: ...", plug=PLUG)
    own = importlib.import_module("acme.main").Own
    built = await app.container.get(own)
    with pytest.raises(TooLate, match="Own is built already"):
        app.container.remove(own)
    assert await app.container.get(own) is built


async def test_a_module_that_is_loaded_while_something_is_built(
    make, load, sdk, caplog
):
    load(
        "late",
        "class Plug(KubedModule):\n    def on_load(self): self.container.remove(Client, 'b')",
    )
    app = make(
        "import late\nfrom kubed.core import Modules\n"
        "@provide\ndef owner(modules: Modules, b: B) -> Owner:\n"
        "    return Owner(modules.load(late.Plug))",
        plug=PLUG + gives("b", "B", "b"),
    )
    await app.container.get(sdk.Owner)
    assert await of(app, sdk.Client, "b") == "b"
    assert "'b' goes on" in caplog.text


async def test_by_two_labels_at_once_it_is_built_and_closed_once(make, sdk):
    source = """
import asyncio
from collections.abc import AsyncIterator
class Plug(KubedModule): ...
@provide
async def a() -> AsyncIterator[A]:
    await asyncio.sleep(0.01)
    yield Client("a")
    BUILT.append("closed")
"""
    app = make("move(Client, 'a', 'x')", plug=source)
    asked = [app.container.get(sdk.Client, label) for label in "axax"]
    assert len({id(each) for each in await asyncio.gather(*asked)}) == 1
    await app.container.aclose()
    assert sdk.BUILT == ["a", "closed"]


def test_with_no_loop(sdk):
    def needs(it): return it  # fmt: skip

    needs.__annotations__["it"] = sdk.A
    c = Container()
    c.register(sdk.A, Recipe(lambda: sdk.Client("a"), SINGLETON))
    c.move(sdk.Client, "a", "b")
    made = c.build_now(needs)
    needs.__annotations__["it"] = sdk.B
    assert c.build_now(needs) is made
    with pytest.raises(TooLate):
        c.remove(sdk.Client, "b")


# -- extension points ------------------------------------------------------------------


async def test_a_server_of_several(make, written, tmp_path):
    written.write(
        "srv",
        "from kubed.core import Server\nclass One(Server):\n"
        "    async def serve(self): ...\n    async def stop(self): ...\n"
        "class Two(One): ...",
    )
    points = {"one": "srv:One", "two": "srv:Two"}
    dist(tmp_path, "srv", "servers.kubed.io", points)
    app = make("from kubed.core import Server\nmove(Server, 'one', None)")
    one = await app.container.get(Server)
    assert type(one).__name__ == "One"
    assert await app.container.get(Server, "one") is one
    app = make("from kubed.core import Server\nremove(Server, 'one')", name="two")
    assert "one" not in app.container.names(Server)
    with pytest.raises(Missing, match=r"removed it.*It was srv:One of srv"):
        await app.container.get(Server, "one")


async def test_a_group_does_not_bring_back_what_was_removed(sdk):
    group, c = Group("clients.example.com"), Container()
    group.add("client", sdk.Client)
    c.remove(sdk.Client)
    with pytest.raises(LookupError, match="the app removed it"):
        await Implementations(group, c).load("client")


# -- commands --------------------------------------------------------------------------

ECS = """
from kubed.core import command, commands
@commands
class Ecs:
    @command
    def find(self): return "found"
    @command
    def scale(self): return "scaled"
"""
LINE = "@command\ndef hi(): return 'hi'\n"


@pytest.fixture
def ecs(written, tmp_path):
    """A package that names its commands, whose files fail when they are imported."""
    written.write("ecs_plug", ECS)
    written.write("bad_plug", "raise RuntimeError('it was loaded')")
    points = {"ecs": "ecs_plug:Ecs", "bad": "bad_plug:bad"}
    dist(tmp_path, "ecs", "commands.acme.kubed.io", points)


def test_an_app_without_serve(make, capsys):
    app = make("remove(Command, 'serve')\n" + LINE)
    assert app.run("hi") == 0
    with pytest.raises(Missing, match=r"no command 'serve': it has schema, hi$"):
        app.run("serve")
    assert "serve" in make(LINE, name="other").container.names(Command)
    with pytest.raises(Missing, match=r"it has schema$"):
        make("remove(Command, 'serve')", name="bare").run("serve")


def test_serve_by_another_name(make):
    app = make("move(Command, 'serve', 'run')\n" + LINE)
    assert sorted(app.container.names(Command)) == ["hi", "run", "schema"]
    for word in ("run", "serve"):  # and whoever starts it as before still can
        with pytest.raises(Missing, match="there is nothing to serve"):
            app.run(word)
    with pytest.raises(Miswired, match="moved to no label"):
        app.container.move(Command, "run", None)
    assert sorted(app.container.names(Command)) == ["hi", "run", "schema"]


def test_an_own_one_around_the_one_that_was_moved(make, capsys):
    app = make(
        "move(Command, 'serve', 'plain serve')\n"
        "@command\nasync def serve(container: Container):\n"
        "    print('before')\n"
        "    return type(await container.get(Command, 'plain serve')).__name__\n"
    )
    assert app.run("serve") == 0
    assert capsys.readouterr().out == "before\nCommand\n"


@pytest.mark.usefixtures("ecs")
def test_commands_stay_unloaded(make, capsys):
    app = make(
        "remove(Command, 'bad')\nmove(Command, 'ecs', 'aws')\n" + LINE,
    )
    assert sorted(app.container.names(Command)) == ["aws", "hi", "schema", "serve"]
    app.container.remove(Command, "serve")
    assert app.run("hi") == 0
    assert "ecs_plug" not in sys.modules and "bad_plug" not in sys.modules
    with pytest.raises(Missing, match="no command 'bad'"):
        app.run("bad")
    assert app.run("aws", "find") == 0
    assert app.run("ecs", "scale") == 0
    assert sorted(app.container.names(Command)) == [
        "aws",
        "aws find",
        "aws scale",
        "hi",
        "schema",
    ]
    assert capsys.readouterr().out == "hi\nfound\nscaled\n"


@pytest.mark.usefixtures("ecs")
def test_what_a_word_leads_to_goes_with_it(make, capsys):
    """Whether it was loaded before or not."""
    app = make("remove(Command, 'ecs scale')\n" + LINE)
    assert app.run("ecs", "find") == 0
    assert "ecs scale" not in app.container.names(Command)
    with pytest.raises(Missing, match=r"no command 'ecs scale': it has find$"):
        app.run("ecs", "scale")
    app.container.meanings.built.clear()
    app.container.remove(Command, "ecs")
    assert sorted(app.container.names(Command)) == ["bad", "hi", "schema", "serve"]


def test_the_commands_of_a_class(make, capsys):
    source = ECS.replace("found", "main")
    app = make(source + "\n", name="acme")
    app.container.move(Command, "ecs find", "look")
    app.container.move(Command, "ecs", "aws")
    assert sorted(app.container.names(Command)) == [
        "aws",
        "aws scale",
        "look",
        "schema",
        "serve",
    ]
    assert app.run("aws", "scale") == 0
    assert app.run("look") == 0
    assert app.run("ecs", "scale") == 0
    assert capsys.readouterr().out == "scaled\nmain\nscaled\n"


def test_a_moved_class_keeps_its_flags(make, capsys):
    app = make("""
from kubed.config import Field
@commands
class Svc:
    def __init__(self, at: Annotated[str, Field(arg="--at")] = "here"): self.at = at
    @command
    def find(self): return self.at
""")
    app.container.move(Command, "svc", "service")
    for word in ("service", "svc"):
        assert app.run(word, "--at", word, "find") == 0
    assert capsys.readouterr().out == "service\nsvc\n"


async def test_a_word_that_others_begin_with_is_one_thing(make, load):
    """What stands for ``ecs`` is made for the word, and stays when more is loaded."""
    app = make(ECS)
    await app.container.get(Command, "ecs")
    source = "class Plug(KubedModule): ...\n@command('ecs more')\ndef more(): ..."
    app.load(load("late", source).Plug)
    app.container.remove(Command, "ecs more")
    await app.container.get(Command, "ecs")


HOOKED = """
from kubed.core import CommandEnded, CommandStarting, after, before
@before({name!r})
def {where}_first(told: CommandStarting): BUILT.append(("{where}", told.command))
@after({name!r})
def {where}_last(told: CommandEnded): BUILT.append(("{where}", told.command))
"""


@pytest.mark.parametrize("own", [False, True])
def test_a_hook_is_for_a_command_by_either_name(make, sdk, own):
    """A module says the name that it knew, and the app the one that it gave."""
    app = make(
        "move(Command, 'hi', 'hello')\n"
        + HOOKED.format(name="hello", where="app")
        + "@command\ndef hi(): ...\n" * own,
        plug="class Plug(KubedModule): ...\n"
        + LINE
        + HOOKED.format(name="hi", where="plug"),
    )
    assert app.run("hello") == 0
    if own:  # and then the old name is the app's own command
        assert sdk.BUILT == [("app", "hello")] * 2
        assert app.run("hi") == 0
        assert sdk.BUILT[2:] == [("plug", "hi")] * 2
        return
    told = [("plug", "hello"), ("app", "hello")]
    assert [*told, *told] == sdk.BUILT
    assert app.run("hi") == 0
    assert [*told, *told] * 2 == sdk.BUILT


def test_a_hook_on_a_command_of_a_group_that_was_moved(make, sdk):
    app = make(
        "move(Command, 'ecs', 'aws')",
        plug="class Plug(KubedModule): ...\n"
        + ECS
        + HOOKED.format(name="ecs find", where="plug"),
    )
    assert app.run("aws", "find") == 0
    assert app.run("ecs", "find") == 0
    assert app.run("aws", "scale") == 0
    assert sdk.BUILT == [("plug", "aws find")] * 4


def test_a_command_whose_class_was_removed(make, capsys):
    """It is there, and is told who removed its class once it is called."""
    app = make(
        "from acme_sdk import Base\nremove(Base)",
        plug="from acme_sdk import Base\n"
        "class Plug(KubedModule): ...\n"
        + ECS.replace("class Ecs:", "@provide(symbol=Base)\nclass Ecs(Base):"),
    )
    for word in ("ecs find", "ecs scale"):
        with pytest.raises(Missing, match=r"the app removed it, in acme\.main \("):
            app.run(*word.split())
    app.container.remove(Command, "ecs find")
    assert "ecs find" not in app.container.names(Command)


def test_what_lies_beside_a_script_is_the_apps(tmp_path):
    """So its remove counts for what a module brings, and not for its own."""
    (tmp_path / "plug.py").write_text(
        "from kubed.core import KubedModule, command\nclass Plug(KubedModule): ...\n"
        "@command\ndef hi(): return 'the module'\n@command\ndef bye(): ...\n"
    )
    (tmp_path / "changes.py").write_text(
        "from kubed.core import Command, command, remove\n"
        "remove(Command, 'hi')\nremove(Command, 'bye')\nremove(Command, 'serve')\n"
        "@command\ndef hi(): return 'the app'\n"
    )
    script = tmp_path / "script.py"
    script.write_text(
        "import changes, plug\nfrom kubed.core import App, Command\n"
        "app = App('script', autoload=False)\napp.load(plug.Plug)\n"
        "print(app.container.names(Command))\napp.run('hi')\n"
    )
    done = subprocess.run([sys.executable, script], capture_output=True, text=True)
    assert (done.stdout, done.stderr) == ("['schema', 'hi']\nthe app\n", "")
