"""The README's example, as it is written there: a real process that answers on a port
with asyncio's own server."""

from __future__ import annotations

import re
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

README = (Path(__file__).parents[1] / "README.md").read_text()
(EXAMPLE,) = re.findall(r"```python\n(.*?)```", README, re.DOTALL)
# Who asks gets the answer only after a moment, which the signal comes in.
SLOW = EXAMPLE.replace(
    "        writer.write(", "        await asyncio.sleep(0.3)\n        writer.write("
)


def free() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


def until(process: subprocess.Popen[str], said: str) -> None:
    for line in process.stderr:
        if said in line:
            return
    raise AssertionError(f"it ended without saying {said!r}")


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_it_serves_and_finishes_its_answer(tmp_path, number):
    port = free()
    (tmp_path / "main.py").write_text(SLOW.replace("8000", str(port)))
    line = [sys.executable, "main.py", "serve"]
    with subprocess.Popen(line, cwd=tmp_path, stderr=-1, text=True) as process:
        until(process, "hello 1 serves Hello")
        with socket.create_connection(("127.0.0.1", port)) as asks:
            asks.sendall(b"GET / HTTP/1.0\r\n")
            asks.settimeout(0.1)
            with pytest.raises(TimeoutError):
                asks.recv(100)
            asks.settimeout(5)
            process.send_signal(number)
            assert asks.recv(100).endswith(b"hello\n")
        said = process.stderr.read()
        assert process.wait(10) == 0
    assert f"stopping Hello: on {number.name}" in said
    assert "stopped Hello, after 0." in said


def test_what_is_taken_comes_out_and_phases_do(tmp_path):
    main = EXAMPLE.replace("app.run(*sys.argv[1:])", "phases()")
    main = main.replace(
        "sys.exit(",
        """
import urllib.request
from kubed.core import command

def ask():
    with urllib.request.urlopen("http://127.0.0.1:8000", timeout=5) as got:
        print(got.read().decode().strip(), flush=True)
@command
async def work(): await asyncio.to_thread(ask)
def phases(): return max([app.run(each) for each in ("start", "work", "stop")])
sys.exit(""",
    )
    port = free()
    (tmp_path / "main.py").write_text(main.replace("8000", str(port)))
    line = [sys.executable, "main.py"]
    run = {"cwd": tmp_path, "capture_output": True, "text": True, "timeout": 30}
    done = subprocess.run(line, **run)
    assert (done.stdout, done.returncode) == ("hello\n", 0), done.stderr
    with socket.create_server(("127.0.0.1", port)):
        done = subprocess.run(line, **run)
    assert done.returncode == 1
    assert "address already in use" in done.stderr
    assert "serves" not in done.stderr
