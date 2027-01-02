"""``HttpModule``: what an app has once ``kubed-http`` is loaded into it.

Every command of an app loads this, so nothing here imports FastAPI, uvicorn or
pydantic.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from kubed.core import (
    KubedModule,
    Label,
    Modules,
    Run,
    Setting,
    Worker,
    hold,
    provide,
    quiet,
)
from kubed.server import Server, ServerModule

from .auth.sign_in import SignIn, sign_in_of
from .endpoints.endpoints import Endpoint
from .endpoints.probes import others
from .serving.assembling import Assembling
from .serving.settings import HttpSettings

if TYPE_CHECKING:
    from .serving.server import HttpServer


class HttpModule(KubedModule):
    """Brings the settings ``server``, ``auth`` and ``oidc``, the ``Server``
    called ``http``, and what answers ``/health``, ``/started`` and ``/ready``."""

    def on_load(self) -> None:
        self.container.values[Modules].load(ServerModule)
        # It writes the path of a websocket at INFO, with any token that is in it.
        hold("uvicorn.error", at="WARNING")
        quiet("kubed.http.requests", at_debug=True)

    @provide(symbol=Annotated[Server, Label("http")])
    async def http(self) -> HttpServer | None:
        """None when there is nothing to serve over HTTP, so that an app with workers
        alone opens no port because this is installed. It is known only now: a hook
        before the command can still have loaded a module with endpoints."""
        for_probes = self._for_probes()
        if not (for_probes or self._wanted()):
            return None
        from kubed.core.errors import Miswired
        from kubed.core.interfaces import ConfigService
        from kubed.core.settings.there import CodedConfig

        from .serving.server import made

        box = self.container
        if type(await box.get(ConfigService)) is CodedConfig:
            raise Miswired(
                "nothing reads the config of this app, so AUTH_TOKEN and the like "
                "would go unheard, and it would be open to everybody: "
                'app.load("config"), of kubed-config, or a ConfigService of your own'
            )
        settings = (await box.get(Setting[HttpSettings], "server")).value
        run = await box.get(Run)
        return await made(box, settings, run, for_probes=for_probes)

    @provide(symbol=SignIn)
    async def sign_in(self) -> SignIn | None:
        """None when nobody is checked. It is asked for by what serves HTTP alone."""
        return await sign_in_of(self.container)

    def _wanted(self) -> bool:
        """Whether there is an endpoint, or somebody who may put something in."""
        box = self.container
        things = [*box.values.values(), *box.built.values()]
        asked: Any = Assembling(None, {})  # type: ignore[arg-type]
        return bool(others(box) or box.hooks.next(asked, things, {}))

    def _for_probes(self) -> bool:
        """Whether an app with workers and no endpoint answers the probes. It does when
        it loads this by name or by class, ``app.load("http")``. What is only installed
        may be there for something else, and the port can be another app's."""
        box = self.container
        modules: Any = box.values.get(Modules)
        named = modules is not None and type(self) in modules.asked_for
        return bool(named and box.names(Worker) and box.names(Endpoint))
