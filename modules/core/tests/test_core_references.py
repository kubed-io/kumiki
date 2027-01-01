"""A value of the config that stands for another one, which a module's client finds."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_keys

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

import pytest
from app_ends import again
from pydantic import SecretBytes, SecretStr
from test_core_keys import HEAD, make, nothing_set, value

from kubed.core import (
    Container,
    KubedError,
    Label,
    NotFound,
    Property,
    Reference,
    References,
    Unavailable,
    known,
    reference,
)
from kubed.core.errors import (
    Invalid,
    Misconfigured,
    Missing,
    Miswired,
    TooLate,
    more_of,
)

pytestmark = pytest.mark.unit

MORE = """
from pydantic import SecretBytes, SecretStr
from kubed.core import (
    Denied, NotFound, Reference, References, SetupError, Unavailable, reference,
)
"""
# A stand-in for a password manager, whose client has to connect.
OP = (
    MORE
    + """
import asyncio
from collections.abc import AsyncIterator
class Plug(KubedModule): ...
VAULT = {"op://v/a": "s3cret-a", "op://v/b": "s3cret-b"}
@config("onepassword")
class OpConfig(Config):
    token: SecretStr = SecretStr("t0ken")
class OnePassword:
    def __init__(self, token): self.token = token
    async def read(self, uri):
        await asyncio.sleep(0)
        SEEN.append(uri)
        if uri not in VAULT: raise NotFound(f"no item at {uri}")
        if isinstance(VAULT[uri], Exception): raise VAULT[uri]
        return VAULT[uri]
@provide
async def connect(onepassword: Property[OpConfig]) -> AsyncIterator[OnePassword]:
    await asyncio.sleep(0)
    SEEN.append("signed in")
    yield OnePassword(onepassword.token.get_secret_value())
    SEEN.append("signed out")
@reference("op")
async def op(uri: str, client: OnePassword) -> str: return await client.read(uri)
"""
)
DB = (
    MORE
    + """
@config("db")
class Db(Config):
    user: str = "me"
    password: SecretStr = SecretStr("")
    other: SecretStr | None = None
    port: int = Field(1, references=True)
key("plain", str, "p")
"""
)


def in_full(error: KubedError) -> str:
    return "; ".join([str(error), *more_of(error)])


@pytest.fixture
def op(make, monkeypatch):
    """An app with a database, and the module that answers ``op://``."""

    def op(more: str = "", plug: str = OP, **env: str) -> Any:
        for name, text in env.items():
            monkeypatch.setenv(name, text)
        app, _ = make(DB + more, plug=plug)
        import plug as module

        return app, module

    return op


# --- Finding it -----------------------------------------------------------------------


async def test_the_value_is_what_the_client_finds(op):
    app, plug = op(DB_PASSWORD="op://v/a", DB_USER="op://v/a")
    assert await value(app, "plain") == "p"
    assert plug.SEEN == []  # nobody asked for the password yet
    found = await value(app, "db")
    assert found.password.get_secret_value() == "s3cret-a"
    assert found.user == "op://v/a"  # plain text, which doesn't say that it follows
    assert plug.SEEN == ["signed in", "op://v/a"]
    assert "s3cret" not in repr(found)
    await app.container.aclose()
    assert plug.SEEN[-1] == "signed out"


def test_from_a_file_a_flag_and_an_env_var_in_a_whole_run(op, tmp_path, capsys):
    file = tmp_path / "config.yaml"
    file.write_text("db: {password: 'op://v/a', port: 'op://v/port'}")
    app, plug = op(
        "@command\ndef show(db: Property[Db]):\n"
        "    return f'{db.password.get_secret_value()} {db.other.get_secret_value()} {db.port}'",
        DB_OTHER="env://WORD",
        WORD="w",
    )
    plug.VAULT["op://v/port"] = b"5432"
    line = "show", "--config-file", str(file), "--db-password", "op://v/b"
    assert app.run(*line) == 0
    assert capsys.readouterr().out == "s3cret-b w 5432\n"
    assert app.run(*line) == 0  # the same line is no other value
    assert plug.SEEN == ["signed in", "op://v/b", "op://v/port"]


async def test_each_reference_is_asked_for_once_and_the_client_is_shared(op):
    app, plug = op(
        "key('many', list[SecretStr], [])\n",
        DB_PASSWORD="op://v/a",
        DB_OTHER="op://v/a",
        MANY='["op://v/b", "as it is"]',
    )
    db, many, again = await asyncio.gather(
        value(app, "db"), value(app, "many"), value(app, "db")
    )
    assert db is again
    assert [each.get_secret_value() for each in many] == ["s3cret-b", "as it is"]
    assert sorted(plug.SEEN) == ["op://v/a", "op://v/b", "signed in"]


@pytest.mark.parametrize(
    "answer",
    [
        "def op(uri): return 'x' + uri[-1]",
        "def op(uri: str, /, *, size: int = 1): return 'xa'",
        "def op(uri, later: Later): return later.text\nclass Later:\n    def __init__(self): self.text = 'xa'",
        "def op(uri, container: Container): return 'xa'",
        "def op(uri): return b'xa'",
    ],
)
async def test_what_can_answer(op, answer):
    app, _ = op(
        plug=MORE + "class Plug(KubedModule): ...\n@reference('op')\n" + answer,
        DB_PASSWORD="op://v/a",
    )
    assert (await value(app, "db")).password.get_secret_value() == "xa"


async def test_plain_text_follows_when_it_says_so(op):
    app, _ = op(
        "key('motto', Annotated[str, Field(references=True)], 'none')\n"
        "def ask(motto: Property[str]): return motto",
        MOTTO="op://v/a",
    )
    import acme.main as main

    assert await app.container.call(main.ask) == "s3cret-a"


def test_a_value_stays_for_as_long_as_the_app_is_there(op, capsys):
    app, plug = op(
        "@command\ndef show(db: Property[Db]): return db.password.get_secret_value()",
        DB_PASSWORD="op://v/a",
    )
    app.run("show")
    plug.VAULT["op://v/a"] = "changed"
    app.run("show")
    again(app).run("show")
    assert capsys.readouterr().out == "s3cret-a\ns3cret-a\nchanged\n"


async def test_who_answers_is_a_thing_in_the_container(op):
    app, plug = op(
        "@reference('op')\ndef mine(uri): return 'the app'", DB_PASSWORD="op://v/a"
    )
    assert app.container.names(Reference) == ["op"]
    assert (await value(app, "db")).password.get_secret_value() == "the app"
    assert plug.SEEN == []


async def test_a_fake_for_a_test(op):
    app, plug = op(DB_PASSWORD="op://v/a")
    app.container.provide(Annotated[Reference, Label("op")], lambda uri: "fake")
    assert (await value(app, "db")).password.get_secret_value() == "fake"
    assert plug.SEEN == []


async def test_one_that_was_moved_answers_by_both_names(op):
    app, _ = op(
        "move(Reference, 'op', 'onep')", DB_PASSWORD="op://v/a", DB_OTHER="onep://x"
    )
    with pytest.raises(Misconfigured, match=r"no item at onep://x"):
        await value(app, "db")
    app.container.provide(Annotated[Property, Label("db")], None)  # not built, so free
    references = await app.container.get(References)
    assert await references.get("op://v/b") == "s3cret-b"


# --- When nobody answers ------------------------------------------------------------


async def test_a_scheme_that_nobody_answers(op):
    app, plug = op(DB_PASSWORD="vault://hunter2", DB_OTHER="op://v/a")
    with pytest.raises(Misconfigured) as failed:
        await value(app, "db")
    assert str(failed.value) == (
        "db.password (env DB_PASSWORD): nothing answers vault://. There is env://, "
        "file://, op://"
    )
    assert "needs references=False" in str(failed.value.detail)
    assert plug.SEEN == []  # and nobody signed in for the other one


async def test_it_names_the_modules_that_are_not_loaded(make, written, monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "op://v/a")
    app, _ = make(DB)
    app.container.meanings.unloaded = lambda: ["onepassword", "vault"]
    with pytest.raises(
        Misconfigured, match=r"installed and not loaded: onepassword, vault$"
    ):
        await value(app, "db")
    plug = written.load("plug", HEAD + OP)
    with pytest.raises(Misconfigured, match=r"plug\.op \(.*gives it, and isn't loaded"):
        await value(app, "db")
    app.load(plug.Plug)
    assert (await value(app, "db")).password.get_secret_value() == "s3cret-a"


async def test_another_scheme_that_is_not_loaded_is_no_help(make, written, monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "vault://x")
    app, _ = make(DB)
    written.load("plug", HEAD + OP)
    with pytest.raises(Misconfigured) as failed:
        await value(app, "db")
    assert "gives it" not in str(failed.value)


async def test_one_that_was_removed_says_so(op):
    app, _ = op("remove(Reference, 'op')", DB_PASSWORD="op://v/a")
    with pytest.raises(Misconfigured, match=r"op://: the app removed it, in acme.main"):
        await value(app, "db")


async def test_two_modules_for_one_scheme(op, written):
    app, _ = op(DB_PASSWORD="op://v/a")
    app.load(written.load("second", HEAD + OP).Plug)
    with pytest.raises(Missing, match="more than one module fills") as failed:
        await value(app, "db")
    assert "for db.password (env DB_PASSWORD): op://v/a" in in_full(failed.value)


# --- Loops ------------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["db", "onepassword"])
async def test_a_client_whose_own_key_needs_it(op, first):
    app, plug = op(DB_PASSWORD="op://v/a", ONEPASSWORD_TOKEN="op://v/b")
    async with asyncio.timeout(5):
        with pytest.raises(Miswired, match="is a cycle") as failed:
            await value(app, first)
    said = str(failed.value)
    for step in ("the config key 'onepassword'", "labelled 'op'", "OnePassword"):
        assert step in said
    assert "for onepassword.token (env ONEPASSWORD_TOKEN)" in in_full(failed.value)
    assert plug.SEEN == []


async def test_two_that_need_each_other(op):
    other = """
@config("vault")
class VaultConfig(Config):
    token: SecretStr = SecretStr("")
@reference("vault")
def vault(uri, vault: Property[VaultConfig]): return "x"
"""
    app, _ = op(
        other, ONEPASSWORD_TOKEN="vault://t", VAULT_TOKEN="op://v/a", DB_PASSWORD="x"
    )
    async with asyncio.timeout(5):
        asked = (value(app, each) for each in ("onepassword", "vault"))
        found = await asyncio.gather(*asked, return_exceptions=True)
    assert all(isinstance(each, Miswired) for each in found), found


async def test_who_answers_asks_by_hand_for_the_key_itself(op):
    plug = (
        "class Plug(KubedModule): ...\n@reference('op')\nasync def op(uri, box: Container):\n"
        "    return (await box.get(Property, 'db')).user"
    )
    app, _ = op(plug=MORE + plug, DB_PASSWORD="op://v/a")
    async with asyncio.timeout(5):
        with pytest.raises(Miswired, match="is a cycle"):
            await value(app, "db")


# --- What goes wrong --------------------------------------------------------------------


async def test_nothing_is_there(op):
    app, plug = op(DB_PASSWORD="op://v/none", DB_OTHER="op://v/blank")
    plug.VAULT["op://v/blank"] = " "
    with pytest.raises(Misconfigured) as failed:
        await value(app, "db")
    assert str(failed.value) == (
        "db.password (env DB_PASSWORD): no item at op://v/none; "
        "db.other (env DB_OTHER): blank text at op://v/blank"
    )
    plug.VAULT |= {"op://v/none": "now", "op://v/blank": "too"}
    assert (await value(app, "db")).password.get_secret_value() == "now"


async def test_what_it_finds_is_checked_and_not_shown(op):
    app, _ = op(DB_PORT="op://v/a")
    with pytest.raises(Misconfigured) as failed:
        await value(app, "db")
    assert str(failed.value).startswith("db.port (env DB_PORT): op://v/a: Input should")
    assert "s3cret" not in in_full(failed.value)


async def test_a_kind_stays_what_it_is(op):
    app, plug = op(DB_PASSWORD="op://v/a")
    plug.VAULT["op://v/a"] = down = Unavailable("it is down", detail="example.com")
    with pytest.raises(Unavailable) as failed:
        await value(app, "db")
    assert in_full(failed.value) == (
        "it is down; example.com; for db.password (env DB_PASSWORD): op://v/a; "
        "while building the config key 'db'"
    )
    assert down.detail == "example.com"  # it may be somebody else's too


async def test_a_client_that_finds_nothing_is_no_missing_secret(op):
    plug = OP.replace('SEEN.append("signed in")', 'raise NotFound("no such account")')
    app, _ = op(plug=plug, DB_PASSWORD="op://v/a")
    with pytest.raises(NotFound, match="no such account") as failed:
        await value(app, "db")
    assert "for db.password" in in_full(failed.value)


async def test_a_bug_stays_a_bug(op):
    app, plug = op(DB_PASSWORD="op://v/a")
    plug.VAULT["op://v/a"] = KeyError("field")
    with pytest.raises(KeyError) as failed:
        await value(app, "db")
    assert not known(failed.value)
    assert "For db.password (env DB_PASSWORD): op://v/a" in failed.value.__notes__


async def test_it_gives_no_text(op):
    app, plug = op(DB_PASSWORD="op://v/a")
    plug.VAULT["op://v/a"] = None
    with pytest.raises(TypeError, match=r"plug\.op \(.*gave a NoneType for op://v/a"):
        await value(app, "db")


async def test_credentials_in_a_reference_are_masked(op):
    app, _ = op(DB_PASSWORD="op://me:hunter2@v/none")
    with pytest.raises(Misconfigured) as failed:
        await value(app, "db")
    assert "hunter2" not in in_full(failed.value)


async def test_build_now_says_that_it_cannot(op):
    app, _ = op(
        "def ask(db: Property[Db]): return db\n"
        "def easy(plain: Property[str]): return plain",
        DB_PASSWORD="op://v/a",
    )
    import acme.main as main

    assert app.container.build_now(main.easy) == "p"
    with pytest.raises(Missing, match="config key 'db' needs the event loop"):
        app.container.build_now(main.ask)
    db = await value(app, "db")
    assert app.container.build_now(main.ask) is db


def test_a_worker_waits_for_one_that_is_down(op, caplog):
    """RULE-61: what is out of reach at the start may come."""
    app, _ = op(
        "from kubed.core import Run, Workers, worker\n"
        "@worker(every=0.01)\ndef work(app: Run, db: Property[Db]):\n"
        "    SEEN.append(db.password.get_secret_value())\n    app.stop()\n"
        "@command\nasync def go(workers: Workers): await workers.run()",
        plug=OP.replace(
            "        SEEN.append(uri)\n",
            "        SEEN.append(uri)\n"
            "        if SEEN.count(uri) < 2: raise Unavailable('down')\n",
        ),
        DB_PASSWORD="op://v/a",
    )
    import acme.main as main

    assert app.run("go") == 0
    assert main.SEEN == ["s3cret-a"]
    assert "s3cret" not in caplog.text


# --- Asking again -----------------------------------------------------------------------


async def test_a_secret_can_be_asked_again(op):
    app, plug = op(DB_PASSWORD="op://v/a", DB_OTHER="env://WORD", WORD="one")
    db, references = await value(app, "db"), await app.container.get(References)
    plug.VAULT["op://v/a"] = "changed"
    assert db.password.get_secret_value() == "s3cret-a"  # by itself nothing reloads
    assert await references.again(db.password) == "changed"
    assert db.password.get_secret_value() == "changed"
    assert (await value(app, "db")) is db
    assert await references.again(db.other) == "one"
    assert await references.again(SecretStr("as it is")) == "as it is"
    assert plug.SEEN == ["signed in", "op://v/a", "op://v/a"]


async def test_bytes_stay_bytes(op):
    app, _ = op("key('raw', SecretBytes)", RAW="op://v/a")
    references = await app.container.get(References)
    assert await references.again(await value(app, "raw")) == b"s3cret-a"


async def test_what_is_gone_when_it_is_asked_again(op):
    app, plug = op(DB_PASSWORD="op://v/a")
    db, references = await value(app, "db"), await app.container.get(References)
    plug.VAULT["op://v/a"] = Unavailable("down")
    with pytest.raises(Unavailable):
        await references.again(db.password)
    assert db.password.get_secret_value() == "s3cret-a"  # the last one still holds
    del plug.VAULT["op://v/a"]
    with pytest.raises(Misconfigured, match=r"db.password \(env DB_PASSWORD\): no it"):
        await references.again(db.password)


async def test_one_that_may_be_missing(op):
    app, plug = op(
        "@config('may')\nclass May(Config):\n"
        "    word: SecretStr | None = Field(None, references='optional')",
        MAY_WORD="op://v/new",
    )
    may, references = await value(app, "may"), await app.container.get(References)
    plug.VAULT["op://v/new"] = "here"
    assert await references.again(may.word) == "here"


# --- Asking by the URI --------------------------------------------------------------------


async def test_code_asks_for_a_uri(op, tmp_path):
    (tmp_path / "text").write_text("in a file\n")
    app, _ = op(
        "class Needs:\n    def __init__(self, references: References): self.of = references",
        WORD="w",
    )
    import acme.main as main

    of = (await app.container.get(main.Needs)).of
    assert await of.get("op://v/a") == "s3cret-a"
    assert await of.get("env://WORD") == "w"
    assert await of.get(f"file://{tmp_path}/text") == "in a file"
    for uri, kind, said in (
        ("op://v/none", NotFound, "no item at op://v/none"),
        ("env://NOT_SET", NotFound, "no env var NOT_SET"),
        ("hunter2", Invalid, "no URI"),
        ("vault://hunter2", Missing, "nothing answers vault://. There is env://"),
    ):
        with pytest.raises(kind, match=said) as failed:
            await of.get(uri)
        assert "hunter2" not in str(failed.value)


# --- What is wrong where it is written ------------------------------------------------


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("@reference('op://')\ndef f(uri): ...", "takes a scheme"),
        ("@reference\ndef f(uri): ...", "takes a scheme"),
        ("@reference('env')\ndef f(uri): ...", "read by the config itself"),
        ("@reference('op')\ndef f(): ...", "no first parameter"),
        ("@reference('op')\ndef f(*, uri): ...", "no first parameter"),
        ("@reference('op')\nclass A: ...", "takes a function"),
        ("@reference('op')\ndef f(uri): yield", "yields"),
        ("class A:\n    @reference('op')\n    def f(self, uri): ...", "of a file"),
    ],
)
def test_a_wrong_one_is_said_at_import(written, line, said):
    with pytest.raises((TypeError, ValueError), match=said):
        written.load("acme.main", HEAD + MORE + line)
