"""``@public`` and ``@requires``, wherever they are written (SIGN-34)."""

from __future__ import annotations

import functools
import itertools

import pytest

from kubed.core import App, Denied, Principal, public, requires
from kubed.core.registry.access import Access, access_in, access_of

pytestmark = pytest.mark.unit

EDITOR = Access(roles=frozenset({"editor"}))
ADMIN = Access(admin=True)
PUBLIC = Access(public=True)

HEAD = """
from __future__ import annotations
import functools
from dataclasses import dataclass
from kubed.core import *
from kubed.core import App
@dataclass(frozen=True)
class Door:
    name: str
    function: object
def door(name):
    def made(function):
        record(Door(name, function), name, function)
        return function
    return made
def logged(function):
    @functools.wraps(function)
    async def around(*args, **given): return await function(*args, **given)
    return around
"""


@pytest.fixture
def doors(written):
    """The mark of each door of an app, by its name."""

    def made(source):
        module = written.load("acme_app.main", HEAD + source)
        app = App("acme", file="acme_app.main", autoload=False)
        there = app.container.records(module.Door)
        return {each.label: access_of(each.thing.function) for each in there}

    return made


def test_who_may():
    reader = Principal("oidc", "u-1", roles={"reader"})
    editor = Principal("oidc", "u-2", roles={"reader", "editor"})
    boss = Principal("oidc", "u-3", admin=True)
    for access in (Access(), EDITOR, ADMIN, PUBLIC):
        access.check(boss)
    EDITOR.check(editor)
    Access().check(reader)
    either = Access(roles=frozenset({"writer", "editor"}))
    with pytest.raises(Denied, match=r"^this needs one of the roles editor, writer$"):
        either.check(reader)
    for who in (reader, editor):
        with pytest.raises(Denied, match=r"^this is for an admin alone$"):
            ADMIN.check(who)


@pytest.mark.parametrize(
    "roles", [(), ("",), (" ",), (["editor"],), (print,), (None,), ("editor", 1)]
)
def test_one_that_says_nobody_is_an_error_where_it_is_written(roles):
    with pytest.raises(TypeError, match="say who may"):
        requires(*roles)
    with pytest.raises(TypeError, match="say who may"):
        requires("editor", admin=True)


def test_two_that_differ_are_an_error():
    for first, second in itertools.permutations(
        (public, requires("editor"), requires(admin=True)), 2
    ):

        def one(): ...

        first(one)
        assert first(one) is one
        with pytest.raises(TypeError, match="says twice"):
            second(one)


def test_the_order_is_no_matter(doors):
    lines = ("@door({0!r})", "@logged", "@requires('editor')")
    source = ""
    for number, order in enumerate(itertools.permutations(lines)):
        source += "\n".join(order).format(str(number))
        source += f"\nasync def f{number}(): ...\n"
    found = doors(source)
    assert found == dict.fromkeys(map(str, range(6)), EDITOR)


def test_public_goes_no_further_than_where_it_is_written():
    """What is around something may be less than that is, and be for everybody."""

    def report(): ...

    @functools.wraps(report)
    def summary(): ...

    public(summary)
    assert (access_of(summary), access_of(report)) == (PUBLIC, None)
    requires("editor")(public_ := functools.wraps(report)(lambda: 1))
    assert (access_of(public_), access_of(report)) == (EDITOR, EDITOR)


def test_on_the_methods_of_a_class(doors):
    assert doors(
        """
class Base:
    @door("kept")
    @requires("editor")
    def kept(self): ...
    @requires("editor")
    @door("over")
    def over(self): ...
    @door("open")
    @public
    def open(self): ...
    @door("plain")
    def plain(self): ...
    @door("static")
    @staticmethod
    @requires("editor")
    def static(): ...
    @requires("editor")
    @door("static_over")
    @staticmethod
    async def static_over(): ...
    @requires("editor")
    @classmethod
    @door("cls")
    def cls(cls): ...
@service
class Desk(Base):
    def over(self): ...
    async def static_over(): ...
    static_over = staticmethod(static_over)
"""
    ) == {
        **dict.fromkeys(("kept", "over", "static", "static_over", "cls"), EDITOR),
        "open": PUBLIC,
        "plain": None,
    }


async def test_a_static_one_that_is_closed_by_its_base_is_still_called(written):
    module = written.load(
        "acme_app.main",
        HEAD
        + """
class Base:
    @door("it")
    @requires("editor")
    @staticmethod
    async def it(n: int): ...
@service
class Desk(Base):
    @staticmethod
    async def it(n: int): return n + 1
""",
    )
    app = App("acme", file="acme_app.main", autoload=False)
    ((_, its, _),) = app.container.records(module.Door)
    assert access_of(its.function) == EDITOR
    assert access_of(module.Desk.it) is None
    assert await its.function(n=1) == 2
    assert app.container.needs_of(its.function).left[0].name == "n"


def test_on_a_class_it_is_for_each_method_that_says_nothing(doors):
    assert doors(
        """
@requires(admin=True)
class Desk:
    @door("wipe")
    def wipe(self): ...
    @door("hello")
    @public
    def hello(self): ...
@service
class More(Desk):
    def wipe(self): ...
    @door("more")
    def more(self): ...
"""
    ) == {"wipe": ADMIN, "hello": PUBLIC, "more": ADMIN}


def test_what_is_written_over_a_traits_is_as_closed(doors):
    assert doors(
        """
class Wipes:
    def __init__(self, desk: Host[object]): ...
    @door("wipe")
    @requires(admin=True)
    def wipe(self): ...
@service
@traits(Wipes)
class Desk:
    def wipe(self): ...
"""
    ) == {"wipe": ADMIN}


def test_the_nearest_class_says_it():
    class Base:
        @public
        def page(self): ...

    @requires("editor")
    class Closed(Base):
        def page(self): ...

    assert access_in(Base, "page") == PUBLIC
    assert access_in(Closed, "page") == EDITOR


def test_on_a_thing_and_not_on_a_method_of_it():
    class Folder:
        def page(self): ...

    folder = public(Folder())
    assert (access_of(folder), access_of(Folder())) == (PUBLIC, None)
    with pytest.raises(TypeError, match="where the method is defined"):
        public(folder.page)
    partial = functools.partial(requires("editor")(lambda n: n), 1)
    assert access_of(partial) == EDITOR


def test_what_answers_for_any_name_has_no_mark():
    from unittest.mock import MagicMock

    thing = MagicMock()
    del thing.__wrapped__
    assert access_of(thing) is None


def test_a_model_of_pydantics_beside_them_is_looked_at_too(doors):
    """Some of what is in its class has an error for whoever looks at it."""
    assert doors(
        """
from pydantic import BaseModel
class Card(BaseModel):
    name: str = "x"
@provide
def card() -> Card: return Card()
@service
class Desk:
    @door("it")
    @public
    def it(self): ...
"""
    ) == {"it": PUBLIC}
