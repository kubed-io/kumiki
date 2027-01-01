"""Plugins and libraries of an app on the core, in memory and in a real process."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import textwrap
from contextlib import asynccontextmanager

import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from gateway_server import asgi_server
from plugin_server import DEMO, copy, listed_by, skill, write
from skill_server import request

from kubed.config import Key
from kubed.core import App, KubedModule, Property, SetupError
from kubed.http.module import HttpModule
from kubed.mcp import DeliverySettings, McpLibrary, McpPlugin, QuickMCP
from kubed.mcp.module import McpModule
from kubed.mcp.protocol import MCPError
from kubed.mcp.serving.assembled import assembled
from kubed.mcp.serving.folders import Folders
from kubed.mcp.serving.settings import DELIVERY

pytestmark = pytest.mark.unit

ENTRY = "skill://acme/demo-guide/SKILL.md"
HEAD = """
import asyncio
from fastmcp.server.middleware import Middleware
from kubed import mcp
from kubed.core import *
from kubed.core import App, KubedError
from kubed.mcp import McpLibrary, McpPlugin
from kubed.mcp.resources import Caller, Entry, Library, collection, item
SEEN = []
"""
NOTES = """
class Shelf:
    def __init__(self): SEEN.append("shelf"); self.notes = {"a": "note a"}
@mcp.library
class Notes(Library):
    scheme = "notes"
    def __init__(self, shelf: Shelf): SEEN.append("notes"); self.shelf = shelf
    @collection("notes")
    def all(self, caller):
        if caller.query.get("fail"): raise Denied("not for you")
        return [Entry(f"notes/{name}") for name in self.shelf.notes]
    @item("notes/{name}")
    async def one(self, caller, name):
        if error := ERRORS.get(name): raise error
        return self.shelf.notes.get(name)
    @collection("shelves/{shelf}")
    def shelf_of(self, caller, shelf): raise NotFound("no such shelf")
    @item("shelves/{shelf}/{name}")
    def on_shelf(self, caller, shelf, name): return shelf
ERRORS = {
    "none": NotFound("no such note", detail="db.example.com"),
    "denied": Denied("not yours"), "down": Unavailable("the shelf is out", detail="db"),
    "setup": SetupError("the password is wrong"), "bug": RuntimeError("hunter2"),
}
"""


@pytest.fixture
def make(written):
    """Both modules are imported above, or ``written`` would forget them."""
    assert issubclass(HttpModule, KubedModule) and issubclass(McpModule, KubedModule)

    def made(source, name="acme", loads=(), **given):
        file = f"{name}_app.main"
        module = written.load(file, HEAD + textwrap.dedent(source))
        app = App(name, file=file, version="1.2.3", autoload=False, **given)
        for each in (McpModule, *loads):
            app.modules.load(each)
        return app, module

    return made


@asynccontextmanager
async def server_of(app):
    server = FastMCP(app.name, mask_error_details=True)
    assert await assembled(app.container, server)
    try:
        yield server
    finally:
        await app.container.aclose()


@asynccontextmanager
async def client_of(app, **options):
    async with server_of(app) as server, Client(server, **options) as client:
        yield client


async def test_one_line_serves_a_folder(make, written) -> None:
    copy(written.root / "acme_app", "plugin")
    app, _ = make('mcp.plugin("plugin")')
    assert app.container.names(McpPlugin) == ["acme_app/plugin"]
    async with client_of(app) as client:
        prompts, agents, uris = await listed_by(client)
        assert (prompts, agents, uris) == (["greet"], ["helper"], [ENTRY])


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_a_client_gets_what_quickmcp_gives_it(make, written, mode) -> None:
    async def all_of(server: FastMCP) -> list[str]:
        async with Client(server, mode=mode) as client:
            said = (
                client.initialize_result
                if mode == "legacy"
                else await request(client, "server/discover")
            )
            found = [
                said,
                *await client.list_resources(),
                *await client.list_resource_templates(),
                *await client.list_prompts(),
                *await client.list_tools(),
                await client.get_prompt("greet", {"who": "Ann"}),
                await request(client, "agents/get", name="helper"),
                await request(
                    client, "resources/directory/read", uri="skill://acme/demo-guide"
                ),
            ]
            for uri in (ENTRY, "skill://acme/demo-guide/_manifest", "agent://acme"):
                found += await client.read_resource(uri)
        return [repr(each) for each in found]

    copy(written.root / "acme_app", "plugin")
    app, _ = make('mcp.plugin("plugin")\n@mcp.instructions\ndef a(): return "Read."')
    old = QuickMCP("acme", version="1", instructions="Read.", environ={})
    old.add_plugin(written.root / "acme_app" / "plugin")
    new = FastMCP("acme", version="1", mask_error_details=True)
    assert await assembled(app.container, new)
    assert await all_of(new) == await all_of(old.server)
    await app.container.aclose()


async def test_a_modules_folder_is_beside_the_apps_and_can_be_removed(
    make, written
) -> None:
    copy(written.root / "acme_app", "plugin")
    write(written.root / "plug", {"plugin/skills/b/SKILL.md": skill("b")})
    plug = written.load(
        "plug.module",
        """
        from kubed import mcp
        from kubed.core import KubedModule
        mcp.plugin("plugin", namespace="plug")
        class Plug(KubedModule): ...
        """,
    )
    own = 'mcp.plugin("plugin")\n'
    app, _ = make(own)  # which hasn't loaded it
    assert app.container.names(McpPlugin) == ["acme_app/plugin"]
    copy(written.root / "both_app", "plugin")
    app, _ = make(own, name="both", loads=[plug.Plug])
    async with client_of(app) as client:
        uris = (await listed_by(client))[2]
        assert uris == ["skill://both/demo-guide/SKILL.md", "skill://plug/b/SKILL.md"]
    gone = own + 'remove(McpPlugin, "plug/plugin")'
    app, _ = make(gone, name="less", loads=[plug.Plug])
    assert app.container.names(McpPlugin) == ["less_app/plugin"]


def test_a_folder_that_isnt_there_is_a_line_for_the_operator(make, caplog) -> None:
    app, _ = make('mcp.plugin("nowhere")')
    with pytest.raises(SetupError, match="nowhere is not a folder") as caught:
        app.run("serve", "--transport", "stdio")
    assert "in the plugin acme_app/nowhere" in str(caught.value.__notes__)


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("def late(): mcp.plugin('plugin')\nlate()", "for the top of a file"),
        ("mcp.plugin('git+https://example.com/x')", "is no folder"),
        ("@mcp.library\nclass Not: ...", "extends Library"),
        ("@mcp.library\nclass Not(Library): ...", "declares no scheme"),
    ],
)
def test_what_cant_be_is_told_where_it_is_written(make, source, said) -> None:
    with pytest.raises((TypeError, ValueError), match=said):
        make(source)


async def test_the_config_says_which_folders(make, monkeypatch) -> None:
    monkeypatch.setenv("FOLDERS", json.dumps([str(DEMO)]))
    app, _ = make(
        """
        key("folders", list[str], [])
        @hook(mcp.Assembling)
        def more(it: mcp.Assembling, folders: Property[list[str]]):
            for each in folders: it.plugins.add(each, namespace="demo")
        """
    )
    async with client_of(app) as client:
        assert (await listed_by(client))[2] == ["skill://demo/demo-guide/SKILL.md"]


async def test_an_app_with_neither_has_nothing_of_it(make) -> None:
    app, _ = make(
        """
        key("folders", list[str], [])
        @mcp.tool
        def one() -> int: return 1
        @hook(mcp.Assembling)
        def more(it: mcp.Assembling, folders: Property[list[str]]):
            for each in folders: it.plugins.add(each)
        """
    )
    async with server_of(app) as server, Client(server) as client:
        plain = FastMCP("plain")
        assert len(server.middleware) == len(plain.middleware) + 1  # the edge
        assert len(server.providers) == len(plain.providers)
        with pytest.raises(ToolError, match="Unknown tool"):
            await client.call_tool("read_resource", {"uri": "x://y"})
        assert not server._extensions
        # The config of the delivery wasn't asked for, and that of the hook was.
        built = str([*app.container.built])
        assert "folders" in built and "delivery" not in built


def test_an_idle_app_with_both_loads_nothing_for_it(tmp_path) -> None:
    source = """
import sys
from kubed import mcp
from kubed.core import App, Denied, NotFound, SetupError, Unavailable, command
from kubed.mcp.resources import Entry, Library, collection, item
SEEN = []
"""
    (tmp_path / "main.py").write_text(
        source
        + NOTES
        + 'mcp.plugin("plugin")\n@command\ndef idle(): ...\n'
        + "app = App('idle', file=__name__, version='1')\n"
        + "assert app.run('idle') == 0\n"
        + "bad = {'fastmcp', 'pydantic', 'fastapi', 'uvicorn'} & set(sys.modules)\n"
        + "assert not bad and 'kubed.mcp.content' not in sys.modules, bad\n",
    )
    done = subprocess.run(
        [sys.executable, "main.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


async def test_a_library_is_made_when_it_is_read_and_shared(make) -> None:
    app, module = make(
        NOTES
        + """
        @mcp.tool
        def count(notes: Notes) -> int: return len(notes.shelf.notes)
        """.replace("\n        ", "\n")
    )
    async with client_of(app) as client:
        assert [str(r.uri) for r in await client.list_resources()] == ["notes://notes"]
        assert module.SEEN == []
        assert (await client.read_resource("notes://notes/a"))[0].text == "note a"
        assert (await client.call_tool("count", {})).data == 1
        assert module.SEEN == ["shelf", "notes"]
        folder = await request(client, "resources/directory/read", uri="notes://notes")
        assert [r["uri"] for r in folder["resources"]] == ["notes://notes/a"]


async def test_the_apps_library_takes_the_place_of_a_modules(make, written) -> None:
    plug = written.load(
        "plug.module",
        """
        from kubed import mcp
        from kubed.core import KubedModule
        from kubed.mcp.resources import Library, item
        @mcp.library
        class Theirs(Library):
            scheme = "notes"
            @item("who")
            def who(self, caller): return "theirs"
        class Plug(KubedModule): ...
        """,
    )
    app, _ = make("", loads=[plug.Plug])
    async with client_of(app) as client:
        assert (await client.read_resource("notes://who"))[0].text == "theirs"
    app, _ = make(NOTES, name="mine", loads=[plug.Plug])
    async with client_of(app) as client:
        assert (await client.read_resource("notes://notes/a"))[0].text == "note a"
        with pytest.raises(MCPError, match="not found"):
            await client.read_resource("notes://who")
    gone = '@mcp.tool\ndef t(): ...\nremove(McpLibrary, "notes")'
    app, _ = make(gone, name="less", loads=[plug.Plug])
    assert app.container.names(McpLibrary) == []
    async with client_of(app) as client:
        assert await client.list_resources() == []


@pytest.mark.parametrize(
    ("name", "number", "said", "level"),
    [
        ("none", -32602, "no such note", logging.DEBUG),
        ("denied", -32603, "not yours", logging.DEBUG),
        ("down", -32603, "the shelf is out", logging.ERROR),
        ("setup", -32603, "It failed, and why is in the server's log", logging.ERROR),
        ("bug", -32603, "It failed, and why is in the server's log", logging.ERROR),
    ],
)
async def test_a_librarys_error_goes_through_the_table(
    make, caplog, name, number, said, level
) -> None:
    caplog.set_level(logging.DEBUG)
    app, _ = make(NOTES)
    async with client_of(app) as client:
        with pytest.raises(MCPError) as caught:
            await client.read_resource(f"notes://notes/{name}")
        assert (caught.value.error.code, caught.value.error.message) == (number, said)
        by_tool = await client.call_tool_mcp(
            "read_resource", {"uri": f"notes://notes/{name}"}
        )
        assert by_tool.is_error and by_tool.content[0].text == said
        code = {"none": "not_found", "denied": "denied", "down": "unavailable"}
        meta = {"code": code[name]} if name in code else None
        assert (by_tool.meta or {}).get("io.kubed/error") == meta
    ours = [r for r in caplog.records if r.name == "kubed.mcp"]
    assert [r.levelno for r in ours] == [level] * 2
    assert "the item 'notes/{name}'" in ours[0].getMessage()
    others = [r for r in caplog.records if r.levelno > logging.DEBUG and r not in ours]
    assert not [r for r in others if "hunter2" in r.getMessage()], others


async def test_the_folders_and_completions_of_a_library_answer_alike(make) -> None:
    app, _ = make(NOTES)
    ref = {"type": "ref/resource", "uri": "notes://shelves/{shelf}/{name}"}
    async with client_of(app) as client:
        for uri in ("notes://shelves/x", "notes://shelves/x/_index.md"):
            with pytest.raises(MCPError, match=r"^no such shelf$"):
                await client.read_resource(uri)
        with pytest.raises(MCPError, match=r"^no such shelf$"):
            await request(client, "resources/directory/read", uri="notes://shelves/x")
        got = await request(
            client,
            "completion/complete",
            ref=ref,
            argument={"name": "name", "value": ""},
            context={"arguments": {"shelf": "x"}},
        )
        assert got["completion"]["values"] == []


async def test_what_fails_while_a_library_is_made_says_nothing(make, caplog) -> None:
    app, _ = make(
        NOTES.replace('SEEN.append("shelf")', "raise NotFound('no such database')")
    )
    async with client_of(app) as client:
        with pytest.raises(MCPError, match="It failed, and why"):
            await client.read_resource("notes://notes/a")
    said = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(said) == 1


SWAP = """
@hook(mcp.Assembling)
def later(it: mcp.Assembling): it.plugins
@mcp.tool
def swap(folder: str, plugins: mcp.Plugins) -> int:
    fresh = plugins.plugin_set()
    fresh.add(folder)
    plugins.serve(fresh)
    return plugins.generation
"""


async def test_plugins_are_replaced_while_it_serves_and_clients_hear(make) -> None:
    app, _ = make(SWAP)
    every = {"resources_list_changed": True, "prompts_list_changed": True}
    async with (
        server_of(app) as server,
        Client(server) as client,
        Client(server) as other,
    ):
        assert await client.list_resources() == []
        async with other.listen(**every) as heard:
            await client.call_tool("swap", {"folder": str(DEMO)})
            both = [await asyncio.wait_for(anext(heard), 5) for _ in range(2)]
            assert len({type(each) for each in both}) == 2
        prompts, agents, uris = await listed_by(client)
        assert (prompts, agents, uris) == (["greet"], ["helper"], [ENTRY])


async def test_a_client_of_the_old_protocol_is_told_on_its_connection(make) -> None:
    app, _ = make(SWAP)
    told = []

    async def heard(message) -> None:
        told.append(getattr(message, "method", None))

    async with (
        server_of(app) as server,
        Client(server, mode="legacy", message_handler=heard) as client,
    ):
        async with Client(server, mode="legacy") as gone:
            await gone.ping()
        await client.call_tool("swap", {"folder": str(DEMO)})
        async with asyncio.timeout(5):
            while len(told) < 2:
                await asyncio.sleep(0.01)
    assert sorted(told) == [
        "notifications/prompts/list_changed",
        "notifications/resources/list_changed",
    ]


async def test_it_is_told_from_another_thread(make) -> None:
    app, _ = make(SWAP)
    async with server_of(app) as server, Client(server) as client:
        plugins = (await app.container.get(Folders)).plugins
        async with client.listen(resources_list_changed=True) as heard:
            await asyncio.to_thread(plugins.add, DEMO)
            await asyncio.wait_for(anext(heard), 5)


@pytest.mark.parametrize("beside", ["", NOTES])
async def test_plugins_that_nobody_said_would_come_are_refused(
    make, caplog, beside
) -> None:
    app, _ = make(beside + "@mcp.tool" + SWAP.partition("@mcp.tool")[2])
    async with client_of(app) as client:
        got = await client.call_tool_mcp("swap", {"folder": str(DEMO)})
        assert got.is_error and "It failed" in got.content[0].text
    assert "Say that they come later" in caplog.text


async def test_an_apps_middleware_sees_what_is_completed_and_isnt_prefixed(
    make,
) -> None:
    app, module = make(
        NOTES
        + """
@mcp.middleware
class Guard(Middleware):
    async def on_request(self, context, call_next):
        SEEN.append(context.method)
        result = await call_next(context)
        if context.method == "tools/call":
            result.content[0].text += " see notes://notes/a"
        return result
@mcp.tool
def t() -> str: return "ok"
@hook(mcp.Assembling)
def named(it: mcp.Assembling): it.delivery.header_prefix = "Acme"
"""
    )
    async with server_of(app) as server, asgi_server(server) as running:
        transport = running.transport(headers={"Acme-Resource-Prefix": "gw+"})
        async with Client(transport) as client:
            got = await client.call_tool("t", {})
            assert got.content[0].text == "ok see gw+notes://notes/a"
            ref = {"type": "ref/resource", "uri": "gw+notes://notes/{name}"}
            await request(
                client,
                "completion/complete",
                ref=ref,
                argument={"name": "name", "value": ""},
            )
    assert "completion/complete" in module.SEEN


async def test_the_instructions_can_depend_on_who_asks(make) -> None:
    app, _ = make(
        """
        key("region", str, "north")
        @mcp.tool
        def t(): ...
        @mcp.instructions
        def about(region: Property[str]):
            return lambda asked: f"{region}, resources {asked.resources}"
        """
    )
    async with server_of(app) as server, Client(server, mode="legacy") as client:
        assert client.initialize_result.instructions == "north, resources on"


def test_the_settings_are_those_of_the_class() -> None:
    its = [each._asdict() for each in Key("delivery", DeliverySettings).settings]
    assert [each._asdict() for each in DELIVERY] == its


@pytest.mark.parametrize("by", ["env", "flag", "file"])
def test_the_delivery_is_a_key_of_the_config(make, monkeypatch, tmp_path, by) -> None:
    app, _ = make(
        """
        @hook(mcp.Assembling)
        def keep(it: mcp.Assembling): it.plugins; SEEN.append(it)
        @command
        async def look(container: Container):
            from fastmcp import FastMCP
            from kubed.mcp.serving.assembled import assembled
            await assembled(container, FastMCP("x"))
        """
    )
    words = []
    if by == "env":
        monkeypatch.setenv("DELIVERY_MAX", "5")
    elif by == "flag":
        words = ["--delivery-max", "5"]
    else:
        (tmp_path / "c.yaml").write_text("delivery: {max: 5}")
        monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "c.yaml"))
    seen = sys.modules["acme_app.main"].SEEN
    assert app.run("look", *words) == 0
    assert seen[0].delivery.resolve(None).max == 5
    assert Property is not None


async def test_an_app_serves_them_again_in_a_second_run(make) -> None:
    app, _ = make(
        NOTES
        + """
class Other(Library):
    scheme = "other"
    @item("x")
    def x(self, caller): return "x"
@hook(mcp.Assembling)
def more(it: mcp.Assembling): it.libraries.add(Other())
"""
    )
    for _ in range(2):
        async with client_of(app) as client:
            assert (await client.read_resource("other://x"))[0].text == "x"
            assert (await client.read_resource("notes://notes/a"))[0].text == "note a"


async def test_a_hook_adds_a_library_that_the_container_made(make) -> None:
    app, module = make(
        NOTES.replace("@mcp.library", "@service")
        + """
@hook(mcp.Assembling)
def more(it: mcp.Assembling, notes: Notes): it.libraries.add(notes)
"""
    )
    async with client_of(app) as client:
        assert (await client.read_resource("notes://notes/a"))[0].text == "note a"
    assert module.SEEN == ["shelf", "notes"]


STDIO = (
    HEAD
    + NOTES
    + """
from pathlib import Path
import sys
@hook(mcp.Assembling)
def later(it: mcp.Assembling): it.plugins
@worker(every=0.3)
async def refresh(plugins: mcp.Plugins):
    if not plugins.served and Path(sys.argv[1], "go").exists():
        plugins.add(Path(sys.argv[1], "demo"))
@mcp.library
class Jobs(Library):
    scheme = "jobs"
    @item("{name}", waits="settled")
    def job(self, caller, name): return "still working"
    async def settled(self, caller, name):
        print("waiting", file=sys.stderr, flush=True)
        return asyncio.Event().wait()
@command
async def serve(server: Server, workers: Workers):
    await workers.start_all()
    await server.serve()
    await workers.stop_all()
sys.exit(App("acme", file=__name__, version="1").run("serve", *sys.argv[2:]))
"""
)


async def test_a_worker_replaces_them_on_standard_input(tmp_path) -> None:
    (tmp_path / "main.py").write_text(STDIO)
    copy(tmp_path)
    told = []

    async def heard(message) -> None:
        told.append(getattr(message, "method", None))

    words = [str(tmp_path / "main.py"), str(tmp_path), "--transport", "stdio"]
    transport = StdioTransport(sys.executable, words)
    async with Client(transport, mode="legacy", message_handler=heard) as client:
        before = [str(r.uri) for r in await client.list_resources()]
        assert before == ["notes://notes"]
        (tmp_path / "go").touch()
        async with asyncio.timeout(10):
            while "notifications/resources/list_changed" not in told:
                await asyncio.sleep(0.05)
        assert ENTRY in [str(r.uri) for r in await client.list_resources()]


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_a_read_that_waits_is_answered_when_it_stops(tmp_path, transport) -> None:
    (tmp_path / "main.py").write_text(STDIO)
    words = [str(tmp_path / "main.py"), str(tmp_path), "--transport", transport]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *words,
        *(("--port", "0") if transport == "http" else ()),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    async def until(text: str) -> str:
        async with asyncio.timeout(20):
            while text not in (line := (await process.stderr.readline()).decode()):
                assert line, "it has ended"
        return line

    about = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "x", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    uri = "jobs://a?wait=30"
    try:
        if transport == "stdio":
            params = {"uri": uri, "_meta": about}
            asked = {"jsonrpc": "2.0", "id": 1, "method": "resources/read"}
            process.stdin.write(
                json.dumps({**asked, "params": params}).encode() + b"\n"
            )
            await until("waiting")
            process.terminate()
            said = (await asyncio.wait_for(process.stdout.readline(), 5)).decode()
        else:
            url = (await until("listening on")).split()[-1]
            async with Client(f"{url}/mcp") as client:
                reading = asyncio.create_task(client.read_resource(uri))
                await until("waiting")
                process.terminate()
                said = (await asyncio.wait_for(reading, 5))[0].text
        assert "still working" in said
        await asyncio.wait_for(process.wait(), 10)
    finally:
        if process.returncode is None:
            process.kill()
