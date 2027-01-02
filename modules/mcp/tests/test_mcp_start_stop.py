"""MCP over more than one command of an app, on standard input and inside HTTP."""

from __future__ import annotations

import pytest
from test_mcp_stdio import start  # noqa: F401 - the fixture

pytestmark = pytest.mark.unit

MAIN = """
@command
async def work():
    await asyncio.sleep(0.6)
    print("worked", file=sys.stderr, flush=True)
@command
async def own(server: Server, module: ServerModule): await module.stop(server)
app = App("acme", version="1.2.3")
for each in sys.argv[2:]:
    try: app.run(each, "--transport", "stdio")
    except KubedError as error: sys.exit(app.report(error))
"""


def test_a_client_is_answered_while_another_command_runs(start):  # noqa: F811
    client = start("", "-", "start", "work", "stop", main=MAIN)
    client.greet()
    client.call(2, seconds=0.1)
    client.call(3, seconds=0.9)  # which the stop finds under way
    code, answers, err, _ = client.end()
    assert code == 0
    assert all("result" in answers[each] for each in (2, 3))
    assert err.index("worked") < err.index("stopping StdioServer")


def test_when_the_client_leaves_it_has_ended_and_the_command_goes_on(start):  # noqa: F811
    client = start("", "-", "start", "work", "stop", "own", main=MAIN)
    client.greet()
    client.process.stdin.close()
    err = client.process.stderr.read()
    assert client.process.wait(20) == 0
    assert err.index("StdioServer has ended by itself") < err.index("worked")


def test_it_has_one_client_in_the_life_of_a_process(start):  # noqa: F811
    words = ("start", "work", "stop", "stop", "start")
    client = start("", "-", *words, main=MAIN)
    client.greet()
    code, _, err, _ = client.end()
    assert code == 2
    assert err.count("the only one that it can have") == 1


def test_one_that_was_left_is_an_error(start):  # noqa: F811
    client = start("", "-", "start", "work", main=MAIN)
    client.greet()
    client.process.stdout.read()
    err = client.process.stderr.read()
    assert client.process.wait(20) == 1
    assert "the server StdioServer still runs" in err


INSIDE = """
@command
async def calls():
    from fastmcp import Client
    async with Client(f"http://127.0.0.1:{sys.argv[1]}/mcp") as client:
        said = await client.call_tool("slow", {"seconds": 0.01})
        print(said.data, flush=True)
app = App("acme", version="1.2.3")
for each in ("start", "calls", "calls", "stop"): app.run(each, "--port", sys.argv[1])
"""


def test_inside_http_it_answers_the_same_way(start):  # noqa: F811
    import socket

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    client = start("", str(port), main=INSIDE)
    out, err = client.process.communicate(timeout=30)
    assert client.process.returncode == 0, err
    assert out.splitlines().count("done") == 2
