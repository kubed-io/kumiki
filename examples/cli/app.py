"""A hello-world app for the command line: it greets, and sometimes refuses."""

from typing import ClassVar

from pydantic import SecretStr

from kubed.mcp import Cli, Command, Component, Config, Field, QuickMCP, Refused, config
from kubed.mcp.cli import Invocation


@config("greeter")
class GreeterSettings(Config):
    greeting: str = Field("Hello", env="GREETING", arg="--greeting")
    name: str = Field("world", env="GREET_NAME", arg="--name")
    punctuation: str = Field("!", env="GREET_PUNCTUATION", arg="--punctuation")
    password: SecretStr | None = Field(None, env="GREET_PASSWORD", arg="--password")


def greet(invocation: Invocation) -> None:
    settings: GreeterSettings = invocation.loaded.config.greeter
    if settings.name == "nobody":
        raise Refused("there is nobody to greet", code=3)
    print(f"{settings.greeting}, {settings.name}{settings.punctuation}")
    if settings.password:
        letters = len(settings.password.get_secret_value())
        print(f"Your password has {letters} letters.")


class Greeter(Component):
    """Brings the settings and the command that reads them."""

    section = GreeterSettings
    commands: ClassVar = {"greet": Command(greet, "load", "print a greeting")}


def build(loaded) -> QuickMCP:
    return QuickMCP("greeter", loaded=loaded)


cli = Cli("kubed-example-cli", build=build, components=[Greeter()])
