# kubed-devtools

**The dev tools for [Kumiki](https://github.com/kubed-io/kumiki), and an [MCP](https://modelcontextprotocol.io/) server whose skills teach an agent to build on it.**

Name it as your project's one development dependency. It brings [pytest](https://docs.pytest.org/) with
a [fixture for your app](#test-an-app), and [Ruff](https://docs.astral.sh/ruff/), and none of it ships
with your app. The server is the extra `kubed-devtools[mcp]`.

## Connect your agent

Give the server a dependency group of its own in your `pyproject.toml`. An app loads every module that is
installed beside it, and the server brings some that your app may not have:

```toml
[dependency-groups]
dev = ["kubed-devtools"]
agents = ["kubed-devtools[mcp]"]
```

Then put this in `.mcp.json` at the project's root, the file
[Claude Code](https://code.claude.com/docs/en/mcp) reads. The client starts the server over stdio with
[uv](https://docs.astral.sh/uv/), and `--isolated` keeps it out of your project's environment:

```json
{
  "mcpServers": {
    "kumiki": {
      "command": "uv",
      "args": ["run", "--isolated", "--only-group", "agents", "kubed-devtools"]
    }
  }
}
```

To serve over HTTP instead, start the server and leave it running:

```sh
uv run --isolated --only-group agents kubed-devtools --transport http
```

and point the client at it:

```json
{
  "mcpServers": {
    "kumiki": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

## Test an app

The fixture `testing` is there once this is installed. With an app in `shop.py`:

```python
import sys

from kubed.core import App, command, service


class Router:
    async def ask(self) -> str:
        raise OSError("the real one, which a test doesn't want")


@service
class Shop:
    def __init__(self, router: Router):
        self.router = router


@command
async def check(shop: Shop):
    return await shop.router.ask()


if __name__ == "__main__":
    sys.exit(App("shop", version="1").run(*sys.argv[1:]))
```

this is `test_shop.py`, which `uv run pytest` runs:

```python
import pytest
from kubed.core import App

from shop import Router, Shop


class FakeRouter:
    async def ask(self) -> str:
        return "all is well"


@pytest.fixture
def app(testing):
    return testing(App("shop", file="shop"), {Router: FakeRouter()})


@pytest.mark.asyncio
async def test_what_it_gives(app, capsys):
    shop = await app.get(Shop)
    assert await shop.router.ask() == "all is well"
    assert await app.run_async("check") == 0
    assert capsys.readouterr().out == "all is well\n"


def test_its_exit_code(app, capsys):
    assert app.run("check") == 0
    assert capsys.readouterr().out == "all is well\n"
```

- **Settings** go by name: `testing(app, server={"port": 0})`. `env={"PORT": "0"}` is for a test of the
  env vars themselves.
- **Nothing of whoever runs the tests counts:** not their env vars, config file or arguments.
- **What a test leaves running is stopped,** such as a server after `await app.run_async("start")`. Your fakes
  are left alone.
- **Make the `App` in the test,** or in a fixture of its own as here, and not at the top of a file.

## The whole server

This file is all of it:

```python
"""The Kumiki plugin over MCP: stdio by default, HTTP when configured."""

from pathlib import Path

from kubed.mcp import Cli, LoadedConfig, QuickMCP

from . import __version__

INSTRUCTIONS = """\
Guides for building on Kumiki, kubed-io's Python framework, which this project uses.

Before you write or change code that imports kubed.mcp, or say how it behaves, read
skill://kumiki/quickmcp/SKILL.md and then the reference page it names for your job.
If you can't read resources, call the read_resource tool with that address;
list_resources shows every guide here."""


def build(loaded: LoadedConfig) -> QuickMCP:
    mcp = QuickMCP(
        "kumiki", loaded=loaded, version=__version__, instructions=INSTRUCTIONS
    )
    mcp.add_plugin(Path(__file__).parent / "plugin")
    return mcp


cli = Cli("kubed-devtools", build=build)
```

[`kubed-mcp`](https://github.com/kubed-io/kumiki/tree/main/modules/mcp) serves the folder. The
repository's [CONTRIBUTING.md](https://github.com/kubed-io/kumiki/blob/main/CONTRIBUTING.md#the-plugin-and-devtools)
says how to add a skill to it.

## License

[MIT](https://github.com/kubed-io/kumiki/blob/main/modules/devtools/LICENSE)
