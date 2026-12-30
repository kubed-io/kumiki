"""A hello-world server reached over HTTP, with a token to get in."""

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse

from kubed.mcp import (
    Cli,
    Component,
    Config,
    Field,
    Inject,
    QuickMCP,
    Readiness,
    config,
)
from kubed.mcp.auth import Principal, TokenAuth, principal


@config("greeter")
class GreeterSettings(Config):
    greeting: str = Field("Hello", env="GREETING", arg="--greeting")


class Greeter(Component):
    """Brings the greeting's setting, and reports on /health and /ready."""

    section = GreeterSettings

    def health(self, section: GreeterSettings) -> dict:
        return {"greeting": section.greeting}

    async def ready(self, section: GreeterSettings) -> Readiness:
        return Readiness(status="ok")


class Greeting(BaseModel):
    message: str
    greeted_by: str


def build(loaded) -> QuickMCP:
    mcp = QuickMCP("greetings", loaded=loaded, distribution="kubed-example-http")

    @mcp.route("GET", "/greetings/{name}", response=Greeting)
    async def get_greeting(request: Request) -> JSONResponse:
        """Greet someone by name."""
        settings = await mcp.resolve(GreeterSettings)
        greeting = Greeting(
            message=f"{settings.greeting}, {request.path_params['name']}.",
            greeted_by=principal().subject,
        )
        return JSONResponse(greeting.model_dump())

    @mcp.tool
    def whoami(caller: Inject[Principal]) -> str:
        """Say who is calling."""
        return caller.subject

    return mcp


cli = Cli("kubed-example-http", build=build, components=[TokenAuth(), Greeter()])
