"""The HTTP example, served by its console script and called as a client would."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from fastmcp import Client

SERVER = str(Path(sys.executable).parent / "kubed-example-http")
TOKEN = "not-a-real-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(scope="module")
def base():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [SERVER, "--transport", "http", "--port", str(port)],
        env={**os.environ, "AUTH_TOKEN": TOKEN},
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            assert server.poll() is None and time.monotonic() < deadline
            try:
                if httpx2.get(f"{url}/started").status_code == 200:
                    break
            except httpx2.TransportError:
                time.sleep(0.05)
        yield url
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_the_probes_need_no_token(base):
    health = httpx2.get(f"{base}/health").json()
    ready = httpx2.get(f"{base}/ready")

    assert health["components"]["greeter"] == {"greeting": "Hello"}
    assert ready.status_code == 200


def test_a_route_needs_the_token(base):
    refused = httpx2.get(f"{base}/greetings/Ada")
    greeted = httpx2.get(f"{base}/greetings/Ada", headers=BEARER)

    assert refused.status_code == 401
    assert greeted.json() == {"message": "Hello, Ada.", "greeted_by": "admin"}


def test_the_openapi_document_describes_the_route(base):
    document = httpx2.get(f"{base}/openapi.json").json()

    route = document["paths"]["/greetings/{name}"]["get"]
    assert route["summary"] == "Greet someone by name."
    assert "Greeting" in document["components"]["schemas"]


def test_the_config_schema_has_the_servers_own_setting(base):
    schema = httpx2.get(f"{base}/config.schema.json").json()

    assert "greeter" in schema["properties"]


async def test_a_tool_knows_who_called(base):
    async with Client(f"{base}/mcp", auth=TOKEN) as client:
        caller = await client.call_tool("whoami")

    assert caller.data == "admin"
