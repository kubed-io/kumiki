"""What can answer a scheme, and ``env://`` and ``file://`` as two of them."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_references

from __future__ import annotations

import asyncio
import os
from typing import Annotated

import pytest
from test_core_keys import HEAD, make, nothing_set, value
from test_core_references import DB, MORE, in_full, op

from kubed.core import (
    App,
    Command,
    Container,
    Label,
    NotFound,
    Reference,
    References,
    Setting,
)
from kubed.core.errors import Misconfigured, Missing, Miswired, TooLate
from kubed.core.serving.references import Unanswered

pytestmark = pytest.mark.unit

SERVICE = "from kubed.core import Label, service\n"
PLUG = MORE + SERVICE + "class Plug(KubedModule): ...\n"
SHOW = "\n@command\ndef show(db: Db): return db.password.get_secret_value()\n"


# --- On whatever @command goes on -------------------------------------------------------

FORMS = {
    "function": "@reference('op')\ndef op(uri, box: Box): return box.open(uri)",
    "async": "@reference('op')\nasync def op(uri, box: Box): return box.open(uri)",
    "method": """
@service
class Vault:
    def __init__(self, box: Box): self.box = box
    @reference('op')
    async def read(self, uri): return self.box.open(uri)
""",
    "method with a need": """
@service
class Vault:
    @reference('op')
    def read(self, uri, /, box: Box): return box.open(uri)
""",
    "static": """
@service
class Vault:
    @reference('op')
    @staticmethod
    def read(uri, box: Box): return box.open(uri)
""",
    "inherited": """
class Base:
    @reference('op')
    def read(self, uri): return self.box.open(uri)
@service
class Vault(Base):
    def __init__(self, box: Box): self.box = box
""",
    "class": """
@reference('op')
class Op:
    def __init__(self, box: Box): self.box = box
    async def __call__(self, uri): return self.box.open(uri)
""",
    "class with a need": """
@reference('op')
class Op(Reference):
    def __call__(self, uri, box: Box): return box.open(uri)
""",
    "by hand": """
@provide(symbol=Annotated[Reference, Label('op')])
class Op(Reference):
    def __init__(self, box: Box): self.box = box
    def __call__(self, uri): return self.box.open(uri)
""",
}
BOX = """
class Box:
    def __init__(self): SEEN.append("box")
    def open(self, uri): return "in " + uri
"""


@pytest.mark.parametrize("form", FORMS.values(), ids=FORMS)
@pytest.mark.parametrize("whose", ["app", "module"])
async def test_what_can_answer_a_scheme(op, form, whose):
    both = SERVICE + BOX + form
    more, plug = (both, PLUG) if whose == "app" else ("", PLUG + both)
    app, _ = op(more, plug=plug, DB_PASSWORD="op://v/a")
    assert (await value(app, "db")).password.get_secret_value() == "in op://v/a"
    references = await app.container.get(References)
    assert await references.get("op://x") == "in op://x"
    assert references.list() == ["env", "file", "op"]


async def test_a_method_of_a_module(op):
    plug = MORE + "class Plug(KubedModule):\n    @reference('op')\n"
    app, _ = op(plug=plug + "    def read(self, uri): return type(self).__name__")
    assert await (await app.container.get(References)).get("op://x") == "Plug"


async def test_more_schemes_are_more_labels(op):
    form = FORMS["class"].replace("'op'", "'op', 'onepassword'")
    app, _ = op(BOX + form + "\nremove(Reference, 'nothing')", plug=PLUG)
    references = await app.container.get(References)
    assert await references.get("op://x") == "in op://x"
    assert await references.get("onepassword://x") == "in onepassword://x"
    app.container.remove(Reference, "file")
    assert references.list() == ["env", "onepassword", "op"]


def test_the_other_methods_of_such_a_class_count(op, capsys):
    form = FORMS["class"] + "    @command\n    def login(self): return 'logged in'\n"
    app, _ = op(BOX + form, plug=PLUG)
    assert app.run("login") == 0
    assert capsys.readouterr().out == "logged in\n"


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("@reference()\ndef f(uri): ...", "takes a scheme"),
        ("@reference('op', 'a b')\ndef f(uri): ...", "takes a scheme"),
        ("@reference('op', each_time=True)\nasync def f(uri): ...", "is async"),
        ("class A:\n    @reference('op')\n    def f(self): ...", "no first parameter"),
        (
            "@reference('op')\nclass A:\n    def __call__(self): ...",
            "no first parameter",
        ),
        (
            "def g():\n    @reference('op')\n    def f(uri): ...\ng()",
            "inside a function",
        ),
        ("class A:\n    @reference('op')\n    def f(self, uri): yield", "yields"),
    ],
)
def test_a_wrong_one_is_said_where_it_is_written(written, line, said):
    with pytest.raises((TypeError, ValueError), match=said):
        written.load("acme.main", HEAD + MORE + line)


# --- env:// and file:// -----------------------------------------------------------------


def test_they_are_read_each_time_and_nobody_waits(op, tmp_path, monkeypatch):
    file = tmp_path / "secret"
    file.write_text("one\n")
    app, _ = op(DB_PASSWORD="env://WORD", DB_OTHER="file://secret", WORD="w")
    monkeypatch.chdir(tmp_path)
    db = app.config.get("db")
    monkeypatch.chdir("/")
    assert db.other.get_secret_value() == "one"
    file.write_text("two\n")
    monkeypatch.setenv("WORD", "new")
    assert db.other.get_secret_value() == "two"
    assert db.password.get_secret_value() == "new"
    file.unlink()
    with pytest.raises(
        ValueError, match=r"^db\.other \(env DB_OTHER\): no file secret$"
    ):
        db.other.get_secret_value()


def test_an_app_without_one_of_them(op):
    app, _ = op("remove(Reference, 'env')", DB_PASSWORD="env://hunter2")
    with pytest.raises(Misconfigured) as failed:
        app.config.get("db")
    said = str(failed.value)
    assert said.startswith(
        "db.password (env DB_PASSWORD): nothing answers env://: the app removed it, in "
        "acme.main"
    )
    assert said.partition("There is ")[2] == "file://, op://"
    assert "hunter2" not in in_full(failed.value)


def test_plain_text_is_no_reference_when_nobody_answers_it(op):
    """RULE-15: what can hold other text too takes only what is answered."""
    more = (
        "remove(Reference, 'env')\nsetting('motto', str, default='', references=True)\n"
    )
    app, _ = op(more, MOTTO="env://WORD", WORD="w")
    assert app.config.get("motto") == "env://WORD"


@pytest.mark.parametrize("there", [True, False])
def test_what_code_sets_is_judged_by_what_is_answered(op, there):
    more = "" if there else "remove(Reference, 'env')\n"
    app, _ = op(more + "setting('motto', str, default='', references=True)\n")
    if there:
        with pytest.raises(Misconfigured, match="can't be a reference"):
            app.config.set("motto", "env://WORD")
        return
    app.config.set("motto", "env://WORD")
    assert app.config.get("motto") == "env://WORD"


async def test_one_that_was_moved_answers_by_both_names_anywhere(op):
    app, _ = op(
        "move(Reference, 'env', 'environment')\n"
        "setting('motto', str, default='', references=True)\n",
        DB_PASSWORD="environment://WORD",
        DB_OTHER="env://WORD",
        MOTTO="env://WORD",
        WORD="w",
    )
    db = app.config.get("db")
    assert db.password.get_secret_value() == db.other.get_secret_value() == "w"
    assert app.config.get("motto") == "w"
    references = await app.container.get(References)
    assert references.list() == ["env", "environment", "file", "op"]


async def test_an_app_has_its_own(op):
    """One that is async is waited for, and then isn't asked each time."""
    app, _ = op(
        "@reference('env')\nasync def mine(uri):\n"
        "    SEEN.append(uri)\n    return f'mine {len(SEEN)}'",
        DB_PASSWORD="env://WORD",
    )
    with pytest.raises(Missing, match=r"has to be waited for"):
        app.config.get("db")
    db = await app.container.get(Setting, "db")
    for _ in range(2):
        assert db.value.password.get_secret_value() == "mine 1"
    await db.resolve()
    assert db.value.password.get_secret_value() == "mine 2"


async def test_a_slow_one_that_is_not_async_is_asked_once(op):
    app, plug = op(
        plug=PLUG
        + "@reference('op')\ndef op(uri):\n    SEEN.append(uri)\n    return 'x'",
        DB_PASSWORD="op://v/a",
    )
    db = await value(app, "db")
    for _ in range(3):
        db.password.get_secret_value()
    assert plug.SEEN == ["op://v/a"]


def test_one_of_an_app_that_is_asked_each_time(op):
    app, _ = op(
        SERVICE
        + "@service\nclass Ring:\n    def __init__(self): self.keys = iter('abc')\n"
        "    @reference('ring', each_time=True)\n"
        "    def next(self, uri): return next(self.keys).encode()\n",
        DB_PASSWORD="ring://x",
    )
    db = app.config.get("db")  # which checks it, and that is the first time
    assert db.password.get_secret_value() == "b"
    assert db.password.get_secret_value() == "c"


def test_what_wraps_one_leaves_it_as_it_is(op, monkeypatch):
    app, _ = op(
        "from kubed.core import Label, wrap\nEnv = Annotated[Reference, Label('env')]\n"
        "@wrap(symbol=Env)\ndef loud(env: Env): return lambda uri: env(uri).upper()",
        DB_PASSWORD="env://WORD",
        WORD="w",
    )
    db = app.config.get("db")
    monkeypatch.setenv("WORD", "x")
    assert db.password.get_secret_value() == "X"


@pytest.mark.parametrize("how", ["config", "container"])
async def test_a_loop_of_what_nobody_waits_for(op, how):
    app, _ = op(
        "@reference('loop', each_time=True)\ndef loop(uri, db: Db): return 'x'",
        DB_PASSWORD="loop://x",
    )
    with pytest.raises(Miswired, match=r"labelled 'loop'.* is a cycle") as failed:
        app.config.get("db") if how == "config" else await value(app, "db")
    assert "for db.password (env DB_PASSWORD): loop://x" in in_full(failed.value)


async def test_what_it_needs_is_waited_for_once(op):
    app, _ = op(
        "WORDS = iter('abcd')\nclass Conn: ...\n"
        "@provide\nasync def conn() -> Conn: return Conn()\n"
        "@reference('slow', each_time=True)\n"
        "def slow(uri, conn: Conn): return next(WORDS)",
        DB_PASSWORD="slow://x",
    )
    with pytest.raises(Missing, match="has to be waited for"):
        app.config.get("db")
    db = await app.config.resolve("db")
    assert db.password.get_secret_value() == "b"
    assert db.password.get_secret_value() == "c"


async def test_a_bug_of_one_says_for_which_setting(op):
    app, _ = op(
        "@reference('bug', each_time=True)\ndef bug(uri): return {}[uri]",
        DB_PASSWORD="bug://me:hunter2@x",
    )
    with pytest.raises(KeyError) as failed:
        app.config.get("db")
    notes = " ".join(failed.value.__notes__)
    assert "For db.password (env DB_PASSWORD): bug://" in notes
    assert "hunter2" not in notes


async def test_without_an_app_they_are_there():
    references = await Container().get(References)
    os.environ["A_WORD"] = "w"
    try:
        assert await references.get("env://A_WORD") == "w"
    finally:
        del os.environ["A_WORD"]
    with pytest.raises(NotFound, match=r"^no env var me:"):
        await references.get("env://me:x")
    with pytest.raises(Unanswered, match=r"vault://\. There is env://, file://"):
        await references.get("vault://hunter2")
