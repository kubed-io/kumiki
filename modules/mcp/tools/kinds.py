"""FastMCP's own tools, resources and prompts, with our answer to an error of each."""

from __future__ import annotations

from typing import Any

from fastmcp.prompts.function_prompt import FunctionPrompt
from fastmcp.resources.function_resource import FunctionResource
from fastmcp.resources.template import FunctionResourceTemplate
from fastmcp.tools.function_tool import FunctionTool

from ..problems.failed import answered


class Tool(FunctionTool):
    async def run(self, arguments: dict[str, Any]) -> Any:
        with answered(f"the tool {self.name}", tool=True, outside=True):
            return await super().run(arguments)


class Prompt(FunctionPrompt):
    async def render(self, arguments: dict[str, Any] | None = None) -> Any:
        with answered(f"the prompt {self.name}", outside=True):
            return await super().render(arguments)


class Resource(FunctionResource):
    async def read(self) -> Any:
        with answered(f"the resource {self.uri}", outside=True):
            return await super().read()

    def convert_result(self, raw_value: Any) -> Any:
        with answered(f"the resource {self.uri}", outside=True):
            return super().convert_result(raw_value)


class Template(FunctionResourceTemplate):
    async def read(self, arguments: dict[str, Any]) -> Any:
        with answered(f"the resource {self.uri_template}", outside=True):
            return await super().read(arguments)

    def convert_result(self, raw_value: Any) -> Any:
        with answered(f"the resource {self.uri_template}", outside=True):
            return super().convert_result(raw_value)
