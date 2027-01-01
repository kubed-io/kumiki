"""What an error is for a client of MCP (RULE-60, RULE-61), and what the log has."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import pytest
from fastmcp import Client, FastMCP
from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context
from fastmcp.server.middleware import Middleware
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS, MISSING_REQUIRED_CLIENT_CAPABILITY
from pydantic import AfterValidator, BaseModel, field_serializer

from kubed import mcp
from kubed.core import (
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
)
from kubed.core.logs.loggers import LEVELS
from kubed.core.registry import registry
from kubed.mcp import put_in
from kubed.mcp.problems.failed import NOTHING
from kubed.mcp.protocol import MCPError

pytestmark = pytest.mark.unit

SECRET = "hunter2"


class Shared: ...


class Model(BaseModel):
    number: int


class StationGone(Unavailable):
    code = "station_gone"


class Loud(NotFound):
    log_level = logging.ERROR


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "CLASSIFIERS", list(registry.CLASSIFIERS))


class Lines(logging.Handler):
    """Every line that any logger writes, each as its text with its traceback."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def take(self) -> list[tuple[str, str, str]]:
        """Those from a warning on, and ours, since it was asked last."""
        said = [
            (each.levelname, each.name, each.getMessage())
            for each in self.records
            if each.levelno >= logging.WARNING or each.name.startswith("kubed.")
        ]
        self.records.clear()
        return said


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> Iterator[Lines]:
    """With everything at ``DEBUG``, as the core sets it."""
    handler, root = Lines(), logging.getLogger()
    theirs = logging.getLogger("fastmcp")
    monkeypatch.setattr(theirs, "propagate", True)
    monkeypatch.setattr(theirs, "handlers", [])
    root.addHandler(handler)
    LEVELS.apply(logging.DEBUG, {"fastmcp": logging.DEBUG, "mcp": logging.DEBUG})
    yield handler
    LEVELS.undo()
    root.removeHandler(handler)


class Asks:
    """A server with a tool, a resource and a prompt that do the same, and its client.
    The server hides nothing by itself."""

    def __init__(self, client: Client) -> None:
        self.client = client

    async def tool(self, name: str = "act", **given: Any) -> tuple[str, str | None]:
        """What a model reads, and the kind for a program."""
        answer = await self.client.call_tool(name, given, raise_on_error=False)
        assert answer.is_error
        meta = (answer.meta or {}).get("io.kubed/error") or {}
        return answer.content[0].text, meta.get("code")

    async def protocol(self, asked: Any) -> tuple[int, str, Any]:
        with pytest.raises(MCPError) as failed:
            await asked
        error = failed.value.error
        return error.code, error.message, error.data

    async def all_three(self) -> list[tuple[Any, ...]]:
        read = self.client.read_resource(f"act://{SECRET}")
        return [
            await self.tool(given=SECRET),
            await self.protocol(read),
            await self.protocol(self.client.get_prompt("act", {"given": SECRET})),
        ]


@asynccontextmanager
async def asks(act: Any, container: Container | None = None, *more: Middleware):
    """``act`` is what each of the three raises, or what it does."""

    async def does(given: str) -> Any:
        if isinstance(act, BaseException):
            raise act
        return act()

    mcp.tool("act")(does)
    mcp.resource("act://{given}")(does)
    mcp.prompt("act")(does)
    server = FastMCP("t", mask_error_details=False)
    for each in more:
        server.add_middleware(each)
    async with Client(put_in(container or Container(), server)) as client:
        yield Asks(client)


NAMES = ("the tool act", "the resource act://{given}", "the prompt act")


@pytest.mark.parametrize(
    ("kind", "number", "level"),
    [
        (Invalid, INVALID_PARAMS, "DEBUG"),
        (NotFound, INVALID_PARAMS, "DEBUG"),
        (Loud, INVALID_PARAMS, "ERROR"),
        (Conflict, INTERNAL_ERROR, "DEBUG"),
        (Denied, INTERNAL_ERROR, "DEBUG"),
        (Unavailable, INTERNAL_ERROR, "ERROR"),
        (StationGone, INTERNAL_ERROR, "ERROR"),
        (KubedError, INTERNAL_ERROR, "ERROR"),
    ],
)
async def test_each_kind_has_its_message_its_code_and_one_line(
    kind, number, level, lines
):
    async with asks(kind("no such region", detail="db.example.com")) as asked:
        tool, *others = await asked.all_three()
    assert tool == ("no such region", kind.code)
    assert others == [(number, "no such region", {"code": kind.code})] * 2
    records = [each for each in lines.records if each.name == "kubed.mcp"]
    assert lines.take() == [(level, "kubed.mcp", f"{name} failed") for name in NAMES]
    assert {each.exc_info[1].detail for each in records} == {"db.example.com"}


def _model() -> None:
    Model.model_validate({"number": SECRET})


def _stop() -> None:
    next(iter(()))


@pytest.mark.parametrize(
    "act",
    [
        SetupError(SECRET),
        RuntimeError(SECRET),
        TimeoutError(SECRET),
        _model,
        _stop,
        ExceptionGroup("g", [NotFound(SECRET), Unavailable("b")]),
        ExceptionGroup("g", [NotFound(SECRET), Invalid("b")]),
        ExceptionGroup("g", [NotFound(SECRET), ValueError("b")]),
    ],
    ids=["setup", "bug", "timeout", "model", "stop", "kinds", "numbers", "a bug in it"],
)
async def test_nothing_is_said_of_a_wrong_setup_a_bug_or_several_kinds(act, lines):
    async with asks(act) as asked:
        answers = await asked.all_three()
    assert answers == [(NOTHING, None), *[(INTERNAL_ERROR, NOTHING, None)] * 2]
    assert all(each.exc_info for each in lines.records if each.name == "kubed.mcp")
    assert lines.take() == [("ERROR", "kubed.mcp", f"{name} failed") for name in NAMES]


async def test_several_of_one_kind_are_said_together():
    async with asks(ExceptionGroup("g", [NotFound("a"), NotFound("b")])) as asked:
        assert await asked.tool(given="") == ("a; b", "not_found")


async def test_one_without_a_message_says_its_kind_and_not_its_class():
    async with asks(StationGone()) as asked:
        assert await asked.tool(given="") == ("It failed: station_gone", "station_gone")


@pytest.mark.parametrize("error", [NotFound, Denied, ToolError, KeyError, SetupError])
async def test_what_is_shared_is_never_the_fault_of_who_asked(error, lines):
    def shared() -> Shared:
        raise error(SECRET)

    container = Container()
    container.register(Shared, Recipe(shared, SINGLETON))

    @mcp.tool
    async def needs(shared: Shared) -> None: ...

    async with asks(None, container) as asked:
        for _ in range(2):  # the second one is no other
            assert await asked.tool("needs") == (NOTHING, None)
    (first, _) = [each for each in lines.records if each.name == "kubed.mcp"]
    assert "Shared" in str(
        [getattr(first.exc_info[1], "building", ""), *_notes(first.exc_info[1])]
    )
    assert lines.take() == [("ERROR", "kubed.mcp", "the tool needs failed")] * 2


def _notes(error: BaseException) -> list[str]:
    return getattr(error, "__notes__", [])


async def test_what_is_made_for_one_call_can_be_about_who_asked():
    def session() -> Shared:
        raise Denied("sign in")

    container = Container()
    container.register(Shared, Recipe(session, TRANSIENT))

    @mcp.tool
    async def mine(shared: Shared) -> None: ...

    async with asks(None, container) as asked:
        assert await asked.tool("mine") == ("sign in", "denied")


async def test_an_error_of_fastmcps_own_says_what_its_author_wrote(lines):
    async with asks(ToolError("the author's own")) as asked:
        tool, *others = await asked.all_three()
    assert tool == ("the author's own", None)
    assert others == [(INTERNAL_ERROR, "the author's own", None)] * 2
    said = [("ERROR", "kubed.mcp", f"{n} failed: the author's own") for n in NAMES]
    assert lines.take() == said


async def test_an_error_of_the_protocol_goes_out_as_it_is_but_not_from_a_tool():
    async with asks(MCPError(-32050, "mine", {"a": 1})) as asked:
        tool, *others = await asked.all_three()
    assert tool == (NOTHING, None)
    assert others == [(-32050, "mine", {"a": 1})] * 2


async def test_a_client_that_lacks_what_a_tool_needs_hears_of_it():
    error = MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, "it needs sampling")
    async with asks(error) as asked:
        call = asked.client.call_tool("act", {"given": ""})
        assert (await asked.protocol(call))[0] == MISSING_REQUIRED_CLIENT_CAPABILITY


def _thirteen(number: int) -> int:
    if number == 13:
        raise RuntimeError(SECRET)
    return number


async def test_wrong_arguments_are_named_and_not_quoted(lines):
    @mcp.tool
    @mcp.prompt
    async def count(number: Annotated[int, AfterValidator(_thirteen)]) -> str: ...

    @mcp.resource("count://{number}/{kind}")
    async def page(number: int, kind: Literal["a", "b"]) -> str: ...

    async with asks(None) as asked:
        client = asked.client
        tool = await asked.tool("count", number=SECRET)
        none = await asked.tool("count", numbers=1)
        bug = await asked.tool("count", number=13)
        others = [
            await asked.protocol(each)
            for each in (
                client.read_resource(f"count://{SECRET}/a"),
                client.read_resource(f"count://1/{SECRET}"),
                client.get_prompt("count", {"number": SECRET}),
                client.get_prompt("count", {}),
            )
        ]
        prompts_bug = await asked.protocol(client.get_prompt("count", {"number": "13"}))
    said, code = tool
    assert said.startswith("number: Input should be a valid integer")
    assert code == "invalid"
    assert none[0].startswith("number: Missing required argument; numbers: Unexpected")
    assert bug == (NOTHING, None)
    assert others == [
        (INVALID_PARAMS, text, {"code": "invalid"})
        for text in (
            "Invalid int value for number",
            "kind: Input should be 'a' or 'b'",
            "Could not convert argument 'number'",
            "Missing required arguments: {'number'}",
        )
    ]
    assert prompts_bug == (INTERNAL_ERROR, NOTHING, None)
    given = "was given wrong arguments"
    assert lines.take() == [
        ("WARNING", "kubed.mcp", f"the tool count {given} (int_parsing)"),
        (
            "WARNING",
            "kubed.mcp",
            f"the tool count {given} (missing_argument, unexpected_keyword_argument)",
        ),
        ("ERROR", "kubed.mcp", "the tool count failed"),
        ("WARNING", "kubed.mcp", f"the resource count://{{number}}/{{kind}} {given}"),
        (
            "WARNING",
            "kubed.mcp",
            f"the resource count://{{number}}/{{kind}} {given} (literal_error)",
        ),
        ("WARNING", "kubed.mcp", f"the prompt count {given}"),
        ("WARNING", "kubed.mcp", f"the prompt count {given}"),
        ("ERROR", "kubed.mcp", "the prompt count failed"),
    ]


class Odd:
    def __repr__(self) -> str:
        return SECRET


class Unsent(Model):
    @field_serializer("number")
    def _number(self, number: int) -> int:
        raise ValueError(SECRET)


async def test_what_fastmcp_can_not_send_is_a_bug(lines):
    @mcp.tool
    async def odd() -> Unsent:
        return Unsent(number=1)

    async with asks(Odd) as asked:
        others = [
            await asked.protocol(asked.client.read_resource("act://x")),
            await asked.protocol(asked.client.get_prompt("act", {"given": "x"})),
        ]
        assert await asked.tool("odd") == (NOTHING, None)
    assert others == [(INTERNAL_ERROR, NOTHING, None)] * 2
    assert [each[0] for each in lines.take()] == ["ERROR"] * 3


async def test_a_name_that_is_not_there_is_answered_by_fastmcp(lines):
    async with asks(None) as asked:
        assert await asked.tool("lost") == ("Unknown tool: 'lost'", None)
        number, *_ = await asked.protocol(asked.client.read_resource("lost://x"))
        assert number == INVALID_PARAMS
        number, *_ = await asked.protocol(asked.client.get_prompt("lost"))
        assert number == INVALID_PARAMS
    assert lines.take() == []


def _who() -> str:
    raise Denied("sign in")


async def test_an_error_of_what_fastmcp_fills_is_looked_up_too():
    @mcp.tool
    async def mine(who: Annotated[str, Depends(_who)]) -> None: ...

    async with asks(None) as asked:
        assert await asked.tool("mine") == ("sign in", "denied")


async def test_a_tool_that_took_too_long_says_so(lines):
    @mcp.tool(timeout=0.01)
    async def slow() -> None:
        await asyncio.sleep(5)

    async with asks(None) as asked:
        said, _ = await asked.tool("slow")
    assert said == "Tool 'slow' execution timed out after 0.01s"
    ((level, name, _),) = lines.take()
    assert (level, name) == ("WARNING", "fastmcp.tools.function_tool")


async def test_one_tool_that_calls_another_can_catch_its_error(lines):
    @mcp.tool
    async def catches(ctx: Context) -> str:
        try:
            await ctx.fastmcp.call_tool("act", {"given": ""})
        except ToolError as error:
            return f"caught: {error}"
        return ""

    @mcp.tool
    async def reads(ctx: Context) -> None:
        await ctx.read_resource(f"act://{SECRET}")

    async with asks(NotFound("no such region")) as asked:
        answer = await asked.client.call_tool("catches")
        assert await asked.tool("reads") == ("no such region", "not_found")
    assert answer.data == "caught: no such region"
    assert [each[2] for each in lines.take()] == [f"{n} failed" for n in NAMES[:2]]


class Refuses(Middleware):
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def on_request(self, context: Any, call_next: Any) -> Any:
        if context.method in ("tools/call", "tools/list"):
            raise self.error
        return await call_next(context)


async def test_another_middleware_can_refuse_by_an_error_too(lines):
    async with asks(None, None, Refuses(Denied("not you"))) as asked:
        assert await asked.tool(given="") == ("not you", "denied")
        listed = await asked.protocol(asked.client.list_tools())
    assert listed == (INTERNAL_ERROR, "not you", {"code": "denied"})
    said = [each[2] for each in lines.take()]
    assert said == ["the tool act failed", "tools/list failed"]


async def test_nothing_is_said_of_a_bug_in_another_middleware():
    async with asks(None, None, Refuses(RuntimeError(SECRET))) as asked:
        assert await asked.tool(given="") == (NOTHING, None)
        listed = await asked.protocol(asked.client.list_tools())
    assert listed == (INTERNAL_ERROR, NOTHING, None)


async def test_an_error_while_closing_is_logged_and_the_answer_stands(lines):
    @asynccontextmanager
    async def breaks():
        try:
            yield Shared()
        finally:
            raise RuntimeError(SECRET)

    container = Container()
    container.register(Shared, Recipe(breaks, TRANSIENT))

    @mcp.tool
    async def fine(shared: Shared) -> str:
        return "fine"

    @mcp.tool
    async def not_fine(shared: Shared) -> str:
        raise NotFound("no such region")

    async with asks(None, container) as asked:
        assert (await asked.client.call_tool("fine")).data == "fine"
        assert await asked.tool("not_fine") == ("no such region", "not_found")
    assert lines.take() == [
        ("ERROR", "kubed.mcp", "the tool fine: closing what it used failed"),
        ("DEBUG", "kubed.mcp", "the tool not_fine failed"),
        ("ERROR", "kubed.mcp", "the tool not_fine: closing what it used failed"),
    ]


async def test_the_log_has_no_argument_and_no_uri_that_was_sent(lines):
    """Not even at ``DEBUG``, where FastMCP writes both."""
    async with asks(ToolError("no")) as asked:
        await asked.all_three()
        await asked.protocol(asked.client.read_resource(f"lost://{SECRET}"))
    form = logging.Formatter()
    servers = [r for r in lines.records if "client" not in r.name]
    assert servers
    assert SECRET not in "\n".join(map(form.format, servers))
