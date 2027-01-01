"""``HttpPlugin``: what an app has once ``kubed-http`` is loaded into it.

Every command of an app loads this, so nothing here imports FastAPI, uvicorn or
pydantic.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Annotated, Any

from kubed.core.interfaces import Server
from kubed.core.logs.loggers import hold, quiet
from kubed.core.registry import Label, Plugin, Property, provide, registry
from kubed.core.registry.later import Later
from kubed.core.run import Run

from .endpoints.endpoints import Endpoint
from .serving.assembling import Assembling
from .serving.settings import SETTINGS

if TYPE_CHECKING:
    from .serving.server import HttpServer


def _section() -> type:
    from kubed.server import ServerSettings

    return ServerSettings


registry.CLASSIFIERS.append(Later("server", SETTINGS, _section))


class HttpPlugin(Plugin):
    """Brings the key ``server`` of the config, and the ``Server`` called ``http``."""

    def on_load(self) -> None:
        # It writes the path of a websocket at INFO, with any token that is in it.
        hold("uvicorn.error", at="WARNING")
        quiet("kubed.http.requests", at_debug=True)

    @provide(symbol=Annotated[Server, Label("http")])
    async def http(self) -> AsyncIterator[HttpServer | None]:
        """None when there is nothing to serve over HTTP, so that an app with workers
        alone opens no port because this is installed. It is known only now: a hook
        before the command can still have loaded a plugin with endpoints."""
        if not self._wanted():
            yield None
            return
        from .serving.server import opened

        box = self.container
        settings: Any = await box.get(Property, "server")
        async with opened(box, settings, await box.get(Run)) as server:
            yield server

    def _wanted(self) -> bool:
        """Whether there is an endpoint, or somebody who may put something in."""
        box = self.container
        things = [*box.values.values(), *box.built.values()]
        asked: Any = Assembling(None, {})  # type: ignore[arg-type]
        return bool(box.names(Endpoint) or box.hooks.next(asked, things, {}))
