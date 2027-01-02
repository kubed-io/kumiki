"""``McpModule``: what an app has once ``kubed-mcp`` is loaded into it.

Every command of an app loads this, so nothing here imports FastMCP, FastAPI or
pydantic.
"""

from __future__ import annotations

from importlib.util import find_spec
from typing import TYPE_CHECKING, Any

from kubed.core import KubedModule, Modules, Run, Setting, hook, provide
from kubed.core.errors import Misconfigured, Missing
from kubed.server import Draining, Server, ServerModule

from .serving.assembling import Assembling
from .serving.folders import Folders, Plugins  # noqa: F401 - they are registered there
from .serving.records import McpLibrary, McpPlugin
from .serving.settings import Transport
from .tools.records import McpPrompt, McpResource, McpTool

if TYPE_CHECKING:
    from .serving.stop import Stop


class McpModule(KubedModule):
    """Brings the settings ``transport`` and ``delivery``, MCP in the app of
    ``kubed-http``, and a ``Server`` on standard input where that is the transport."""

    stop: Stop | None = None  # of the HTTP server that it is in

    def on_load(self) -> None:
        self.container.values[Modules].load(ServerModule)
        if find_spec("kubed.http") is not None:
            from kubed.http.serving.assembling import Assembling as Http

            async def put_inside(http: Any) -> None:
                await self._put_inside(http)

            put_inside.__annotations__["http"] = Http
            self.container.hook(Http, put_inside, when=self._wanted)

    def _wanted(self) -> bool:
        """Whether there is something to ask for, or somebody who may put it in."""
        box = self.container
        kinds = (McpTool, McpResource, McpPrompt, McpPlugin, McpLibrary)
        if any(box.names(kind) for kind in kinds):
            return True
        things = [*box.values.values(), *box.built.values()]
        asked: Any = Assembling(None)  # type: ignore[arg-type]
        return box.hooks.next(asked, things, {}) is not None

    async def _transport(self) -> Transport:
        has_http = "http" in self.container.names(Server)
        given = (await self.container.get(Setting[Transport | None], "transport")).value
        if given == "http" and not has_http:
            raise Misconfigured(
                "the transport is http, and this app has no HTTP server: install "
                "kubed-http, or set the transport to stdio"
            )
        return given or ("http" if has_http else "stdio")

    async def _put_inside(self, http: Any) -> None:
        self.stop = None
        if await self._transport() == "http":
            from .serving.inside import put_inside

            settings: Any = (await self.container.get(Setting, "server")).value
            self.stop = await put_inside(
                self.container,
                http.app,
                getattr(settings, "public_url", None),
                getattr(settings, "allowed_hosts", ()),
                getattr(settings, "allowed_origins", ()),
                sign_in=await self._sign_in(),
            )

    async def _sign_in(self) -> Any:
        from kubed.http.auth import SignIn

        box = self.container
        return await box.get(SignIn) if box.knows(SignIn) else None

    @hook(Draining)
    def end_listening(self) -> None:
        if self.stop is not None:
            self.stop.record()

    @provide(symbol=Server)
    async def server(self) -> Server | None:
        """The one server of an app. On standard input it is MCP's own, and else it is
        the one that is there without this, which MCP is a part of when it is HTTP."""
        box = self.container
        if self._wanted() and await self._transport() == "stdio":
            from .serving.stdio import GRACEFUL, made

            # It is that of kubed-http, which an app on standard input may not have.
            graceful = GRACEFUL
            if "server" in box.names(Setting):
                its: Any = (await box.get(Setting, "server")).value
                graceful = getattr(its, "graceful_timeout", GRACEFUL)
            if (server := await made(box, await box.get(Run), graceful)) is not None:
                return server
        if (default := box.meanings._default_of(Server)) is not None:
            return await box.resolve(default)
        if len(names := box.names(Server)) > 1:
            there = ", ".join(map(repr, sorted(names)))
            raise Missing(
                f"Server alone could be any of several: the labels are {there}. Name "
                "the default with container.set_default(Server, ...)"
            )
        return await box.get(Server, names[0]) if names else None
