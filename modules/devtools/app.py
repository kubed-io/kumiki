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
