"""A hello-world MCP server: greet, count, shout and nap."""

from pathlib import Path
from typing import ClassVar

from kubed.mcp import Cli, Inject, QuickMCP
from kubed.mcp.bus import Bus
from kubed.mcp.entrypoints import Group, Implementations
from kubed.mcp.queue import Inbox
from kubed.mcp.resources import Caller, Entry, Library, collection, item
from kubed.mcp.store import Store
from kubed.mcp.tasks import TasksComponent


class Greeter:
    """One way to greet. Another package can add its own through the group below."""

    kind: ClassVar[str]

    def greet(self, name: str) -> str:
        raise NotImplementedError


class Polite(Greeter):
    kind = "polite"

    def greet(self, name: str) -> str:
        return f"Good day, {name}."


class Shouty(Greeter):
    kind = "shouty"

    def greet(self, name: str) -> str:
        return f"HELLO {name.upper()}!"


GREETERS = Group("greeters.example_mcp.kubed.io", base=Greeter, name_attr="kind")


class Jokes(Library):
    """Jokes, served under joke://."""

    scheme = "joke"
    jokes: ClassVar = {"bee": "Why is a bee's hair sticky? It uses a honeycomb."}

    @collection("jokes", description="Every joke")
    def all(self, caller: Caller) -> list[Entry]:
        return [Entry(f"jokes/{name}") for name in self.jokes]

    @item("jokes/{name}", mime_type="text/plain")
    def one(self, caller: Caller, name: str) -> str | None:
        return self.jokes.get(name)


def build(loaded) -> QuickMCP:
    mcp = QuickMCP("hello-world", loaded=loaded)
    mcp.add_plugin(Path(__file__).parent / "plugin")
    mcp.add_library(Jokes())
    mcp.add_group(GREETERS)

    @mcp.tool
    async def greet(
        name: str,
        greeters: Inject[Implementations[Greeter]],
        style: str = "polite",
    ) -> str:
        """Greet someone, politely or not."""
        greeter = await greeters.load(style)
        return greeter.greet(name)

    @mcp.tool
    async def count(thing: str, store: Inject[Store]) -> int:
        """Count one more of something."""
        return await store.update(thing, lambda n: (n or 0) + 1, create=True)

    @mcp.tool
    async def leave_note(to: str, text: str, inbox: Inject[Inbox]) -> None:
        """Leave a note for someone."""
        await inbox.send(to, text)

    @mcp.tool
    async def read_notes(me: str, inbox: Inject[Inbox]) -> list[str]:
        """Read your notes, then forget them."""
        notes = await inbox.take(me, reader=me)
        await inbox.ack(me, [note_id for note_id, _ in notes])
        return [text for _, text in notes]

    @mcp.tool
    async def shout(text: str, bus: Inject[Bus]) -> str:
        """Shout on the bus and report what a listener heard."""
        async with bus.listen("shouts") as shouts:
            await bus.publish("shouts", text.upper())
            return await anext(shouts)

    @mcp.tool(task=True)
    async def nap(dream: str) -> str:
        """Take a nap, as a background task."""
        return f"Woke up after dreaming of {dream}."

    return mcp


cli = Cli("kubed-example-mcp", build=build, components=[TasksComponent()])
