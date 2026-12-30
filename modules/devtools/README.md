# kubed-devtools

**The dev tools for [Kumiki](https://github.com/kubed-io/kumiki), and an [MCP](https://modelcontextprotocol.io/) server whose skills teach an agent to build on it.**

Name it as your project's one development dependency. It brings [pytest](https://docs.pytest.org/),
[Ruff](https://docs.astral.sh/ruff/) and the server, and none of it ships with your app.

## Connect your agent

In a project that has `kubed-devtools` as a development dependency, put this in `.mcp.json` at its
root, the file [Claude Code](https://code.claude.com/docs/en/mcp) reads. The client starts the server
over stdio with [uv](https://docs.astral.sh/uv/):

```json
{
  "mcpServers": {
    "kumiki": {
      "command": "uv",
      "args": ["run", "kubed-devtools"]
    }
  }
}
```

To serve over HTTP instead, start the server and leave it running:

```sh
uv run kubed-devtools --transport http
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
