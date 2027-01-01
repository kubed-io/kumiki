"""What the config knows to be secret is in no line, whoever writes it."""

# ruff: noqa: F401, F811 - the fixtures are those of test_core_logging

from __future__ import annotations

import io
import json
import logging
import logging.handlers
import queue
from dataclasses import dataclass
from typing import Annotated, Any

import pytest
from pydantic import Secret, SecretBytes, SecretStr
from test_core_logging import make, nothing_set, said

from kubed.core import App, KubedError, Label, Setting, setting
from kubed.core.errors import Misconfigured
from kubed.core.logs import masks

pytestmark = pytest.mark.unit

TOKEN = 'pa"ss wörd/1'
KEY = f"""
from pydantic import SecretStr
@setting("router")
class Router:
    token: SecretStr = setting(default=SecretStr({TOKEN!r}))
"""


@pytest.fixture
def heard(make):
    """What a handler of somebody else's, put on after ours, is handed."""
    records: list[logging.LogRecord] = []

    class Theirs(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    theirs = Theirs()

    def heard(body: str, *words: str, source: str = KEY) -> list[logging.LogRecord]:
        app = make(f"""{source}
@command
def go(app: App, router: Router):
    token = router.token.get_secret_value()
    {body}
""")
        app.container.provide(logging.Handler, theirs)
        app.run("go", *words)
        return records

    yield heard, theirs
    logging.getLogger().removeHandler(theirs)


PUT = "logging.getLogger().addHandler(app.container.values[logging.Handler])\n    "


@pytest.mark.parametrize(
    "body",
    [
        "log.info('with ' + token)",
        "log.info('with %s', token)",
        "log.info('with %r', {'token': token})",
        "log.info('with %d', token)",
        "log.info('with', extra={'token': token})",
        "log.info('with', extra={'all': [{'token': token}, (token,)]})",
        "import json; log.info('with %s', json.dumps(token))",
        "from urllib.parse import quote; log.info('with %s', quote(token, safe=''))",
        "log.info('with', exc_info=ValueError(token))",
        "log.info('with', exc_info=Unavailable('no', detail=token))",
        "log.info('with', exc_info=Unavailable(token))",
        "log.info('with amqp://bob:' + 'x1y2@example.com')",
        "log.info('with', extra={'url': 'amqp://bob:' + 'x1y2@example.com'})",
    ],
)
@pytest.mark.parametrize("format", ["text", "json"])
def test_it_is_in_no_line_and_no_handler(heard, capsys, body, format):
    run, _ = heard
    (record,) = run(PUT + body, "--log-format", format)
    written = capsys.readouterr().err
    there = [
        written,
        logging.Formatter().format(record),
        *map(str, vars(record).values()),
    ]
    if "detail=" in body:  # which an error has as an attribute, and says nowhere
        there = [written]
    ways = {TOKEN, repr(TOKEN)[1:-1], json.dumps(TOKEN)[1:-1], "pa%22ss", "x1y2"}
    assert "with" in written and "***" in written
    for each in there:
        assert not [way for way in ways if way in each]


def test_what_has_no_secret_is_handed_on_as_it_is(heard):
    run, _ = heard
    (record,) = run(
        PUT + "log.info('a %s', 1, exc_info=ValueError('b'), extra={'c': [2]})"
    )
    assert (record.msg, record.args, record.c) == ("a %s", (1,), [2])
    assert record.exc_info and str(record.exc_info[1]) == "b"


def test_a_record_can_be_handed_to_a_queue(heard, capsys):
    run, _ = heard
    body = """import logging.handlers, queue
    logging.getLogger().addHandler(q := logging.handlers.QueueHandler(queue.Queue()))
    log.info('with %s', token, extra={'n': token})
    logging.getLogger().removeHandler(q)
    import pickle
    print(pickle.loads(pickle.dumps(q.queue.get())).__dict__["n"])"""
    run(body)
    assert capsys.readouterr().out == "***\n"


def test_what_is_reported_to_a_person(make, capsys):
    app = make(
        KEY
        + """
@command
def go(router: Router):
    raise Unavailable("no " + router.token.get_secret_value(), detail="amqp://a:b@example.com")
"""
    )
    with pytest.raises(KubedError) as caught:
        app.run("go")
    app.report(caught.value)
    assert capsys.readouterr().err == "acme: no ***\n  amqp://***@example.com\n"


def test_one_that_code_set_and_one_that_was_read_before(make, capsys):
    source = """
from pydantic import SecretStr
setting("one", SecretStr)
setting("two", SecretStr, default="before-it-ran")
@command
def go(): log.info("set-by-code before-it-ran")
"""
    app = make(source)
    app.container.provide(Annotated[Setting, Label("one")], SecretStr("set-by-code"))
    app.container.build_now(_two)
    app.run("go")
    assert capsys.readouterr().err.endswith(": *** ***\n")


def _two(two: Setting[Any]) -> Any: ...


# --- Which secrets there are ------------------------------------------------------------


@dataclass
class Plain:
    at: Any


@setting
@dataclass
class Model:
    token: SecretStr = setting()  # noqa: RUF009
    more: dict[str, Any] = setting()  # noqa: RUF009


@pytest.fixture
def known():
    masks.KNOWN.forget()
    yield masks.KNOWN
    masks.KNOWN.forget()


@pytest.mark.parametrize(
    "value",
    [
        SecretStr("longenough"),
        SecretBytes(b"longenough"),
        Secret[dict]({"a": ["longenough"]}),
        [{"a": (SecretStr("longenough"),)}],
        Plain(SecretStr("longenough")),
        Model(token=SecretStr("x"), more={"deep": SecretStr("longenough")}),
    ],
)
def test_they_are_found_at_any_depth(known, value):
    masks.keep(value)
    assert masks.masked("xlongenoughx") == "x***x"


@pytest.mark.parametrize(
    ("secret", "text", "then"),
    [
        ("1", "1 of 11, x1", "*** of 11, x1"),
        ("guest", "guests and guest.", "guests and ***."),
        ("", "as it is", "as it is"),
        ("  padded-one\n", "a padded-one b", "a *** b"),
        ("longer-one-2", "longer-one-2", "***"),
        ("a\nlong\nkey-of-many", r"'a\nlong\nkey-of-many'", "'***'"),
    ],
)
def test_what_is_masked_of_a_text(known, secret, text, then):
    masks.keep([SecretStr(secret), SecretStr("longer-one")])
    assert masks.masked(text) == then


def test_a_circle_ends(known):
    circle: list[Any] = [SecretStr("longenough")]
    circle.append(circle)
    masks.keep(circle)
    assert masks.masked("longenough") == "***"


def test_one_behind_a_reference_is_heard_of_each_time_it_is_read(
    make, capsys, tmp_path, monkeypatch
):
    file = tmp_path / "token"
    file.write_text("the-first-one")
    monkeypatch.setenv("ROUTER_TOKEN", f"file://{file}")
    app = make(
        KEY
        + f"""
from pathlib import Path
@command
def go(router: Router):
    log.info("a %s", router.token.get_secret_value())
    Path({str(file)!r}).write_text("the-second-one")
    log.info("b %s", router.token.get_secret_value())
"""
    )
    app.run("go")
    a, b = capsys.readouterr().err.splitlines()
    assert a.endswith("a ***") and b.endswith("b ***")


# --- One that a module's client finds ---------------------------------------------------

OP = """
from kubed.core import reference
class Plug(KubedModule): ...
@reference("op")
async def op(uri: str) -> str: return "s3cret-found"
"""
DB = """
from pydantic import SecretStr
@setting("db")
class Db:
    password: SecretStr = setting(default=SecretStr(""))
@command
def go(db: Db): log.warning("it is %s", db.password.get_secret_value())
"""


def test_what_was_found_is_masked(make, capsys, monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "op://v/a")
    assert make(DB, plug=OP).run("go") == 0
    assert capsys.readouterr().err.endswith(" WARNING acme.poll: it is ***\n")


def test_what_is_logged_cannot_wait_for_a_client(make, monkeypatch):
    monkeypatch.setenv("LOG_FORMAT", "op://v/a")
    own = """
@setting("logging")
class Own(Logging):
    format: str = setting(default="text", references=True)
"""
    app = make(DB + own, plug=OP)
    with pytest.raises(Misconfigured, match="before that is built"):
        app.run("go")
