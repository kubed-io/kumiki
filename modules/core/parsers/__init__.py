"""The formats that the core brings: JSON, TOML and YAML. What reads one is imported
when somebody first has a text in it. The library for YAML is the app's to install."""

from __future__ import annotations

from typing import Any

from ..errors import Missing
from ..interfaces.parser import Parser
from ..registry.parsers import parser


@parser("json")
class Json(Parser):
    def loads(self, text: str) -> Any:
        import json

        return json.loads(text)

    def dumps(self, data: Any) -> str:
        import json

        return json.dumps(data, indent=2, ensure_ascii=False)


@parser("toml")
class Toml(Parser):
    def loads(self, text: str) -> Any:
        import tomllib

        return tomllib.loads(text)


@parser("yaml", "yml")
class Yaml(Parser):
    def loads(self, text: str) -> Any:
        return _yaml().safe_load(text)

    def dumps(self, data: Any) -> str:
        return _yaml().safe_dump(data, sort_keys=False, allow_unicode=True)


def _yaml() -> Any:
    try:
        import yaml
    except ImportError:
        raise Missing("YAML needs a library here: install pyyaml") from None
    return yaml
