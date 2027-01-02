"""The plugins and the libraries of an app's MCP server, and what comes with them.

An app that has neither has nothing of it: no FastMCP is loaded here, and ``Folders``
puts it in the server when somebody first has one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Any

from kubed.core import Container, Setting, hook, provide
from kubed.core.errors import Missing, Miswired
from kubed.server import Draining

from .records import McpLibrary, McpPlugin

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from ..content import Content
    from ..delivery.delivery import _Resolver
    from ..plugins.plugins import Plugins as Plugins
    from ..resources.libraries import Libraries
    from .stop import Stop
    from .told import Told
else:

    class Plugins:
        """The plugins of the server, for what changes them while it serves. They are
        there once the server is, so what starts such a worker needs that first:

            @worker(every=60)
            async def refresh(plugins: mcp.Plugins, shelf: Shelf):
                fresh = plugins.plugin_set()
                for folder in await shelf.folders():
                    fresh.add(folder)
                plugins.serve(fresh)

            @before("serve")
            async def begin(server: Server, workers: Workers):
                await workers.start("refresh")
            @after("serve")
            async def finish(workers: Workers): await workers.stop("refresh")

        Requests read one set or the other, and the clients are told that there is
        something new. A type checker sees the class of that name in
        ``kubed.mcp.plugins``. This one loads nothing.
        """


@provide
class Folders:
    """What the one server of a run has of them."""

    def __init__(self, container: Container) -> None:
        self._container = container
        self._server: FastMCP | None = None
        self._last: Any = None  # the middleware that the app's own come after
        self._content: Content | None = None
        self._stop: Stop | None = None
        self._told: Told | None = None
        self._ready = False

    def begin(self, server: FastMCP) -> None:
        """For ``server``, which has no middleware of the app's yet. An app can serve
        again, and has a new one then."""
        self._content = self._stop = self._told = None
        self._ready = False
        self._server, self._last = server, server.middleware[-1]

    @property
    def content(self) -> Content:
        if self._content is not None:
            return self._content
        if self._server is None:
            raise Missing(
                "no MCP server is put together yet, so there is nothing to put a "
                "plugin in: ask for this in a hook on mcp.Assembling, or after that, "
                "as a command does that needs the Server first"
            )
        self._refuse_late()
        from ..content import add_content
        from ..problems.edge import Edge
        from .stop import Stop

        self._stop = Stop()
        there = self._server.middleware
        with self._before_the_apps():
            self._content = add_content(
                self._server, self._container, stop=self._stop, on_core=True
            )
            edge = next(each for each in there if isinstance(each, Edge))
            there.remove(edge)
            there.insert(0, edge)  # around all of it
        return self._content

    @property
    def plugins(self) -> Plugins:
        plugins = self.content.plugins
        if self._told is None:
            self._refuse_late()
            from .told import Told

            self._tools()
            plugins.prepare()
            assert self._server is not None
            self._told = Told(self._server)
            self._server.add_middleware(self._told)
        return plugins

    @property
    def libraries(self) -> Libraries:
        libraries = self.content.libraries
        self._tools()
        return libraries

    @property
    def delivery(self) -> _Resolver:
        return self.content.resolver

    async def put_in(self) -> None:
        """What was known while the code was written. The app's own goes first: of two
        prompts of one name it is the later one that gets another."""
        box = self._container
        folders = box.records(McpPlugin, use=True)
        for label, each, _ in sorted(folders, key=lambda one: not one.apps):
            with _said_where(f"the plugin {label}"):
                self.plugins.add(each.folder, each.namespace)
        for label, each, _ in box.records(McpLibrary, use=True):
            if label != each.scheme:
                raise Miswired(
                    f"the library of {each.scheme}:// was moved to {label!r}, and it "
                    "answers the scheme that its class has. Extend the class instead"
                )
            self.libraries.add_class(each.cls)

    async def get_ready(self) -> None:
        """Once nothing more is put in: the config is read, if there is a use for it."""
        if (content := self._content) is not None:
            settings: Any = (await self._container.get(Setting, "delivery")).value
            content.resolver.delivery = settings
            if self._told is not None:
                content.plugins.on_serve = self._told.changed
        self._ready = True

    @hook(Draining)
    def end_waits(self) -> None:
        if self._stop is not None:
            self._stop.record()

    def _refuse_late(self) -> None:
        """FastMCP takes no extension once it serves, and a plugin needs three."""
        if self._ready:
            raise Miswired(
                "the MCP server was put together without plugins, and takes none "
                "while it serves. Say that they come later, in a hook on "
                "mcp.Assembling: it.plugins is enough"
            )

    def _tools(self) -> None:
        """``list_resources`` and ``read_resource``. What writes a gateway's prefix
        comes with them, and has to see what the app's middlewares say."""
        with self._before_the_apps():
            self.content.plugins.serve_tools()

    @contextmanager
    def _before_the_apps(self) -> Iterator[None]:
        """What is added in this goes around the app's own middlewares, whether those
        are there already or not."""
        assert self._server is not None
        there = self._server.middleware
        at = next(n for n, each in enumerate(there) if each is self._last) + 1
        theirs = there[at:]
        del there[at:]
        try:
            yield
        finally:
            self._last = there[-1]
            there += theirs


@contextmanager
def _said_where(what: str) -> Iterator[None]:
    try:
        yield
    except Exception as error:
        with suppress(Exception):
            error.add_note(f"in {what}")
        raise


@provide(symbol=Plugins)
def _plugins(folders: Folders) -> Any:
    return folders.plugins
