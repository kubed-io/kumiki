"""A prompt's address read with ``?arguments=``: the prompt rendered, or refused."""

from __future__ import annotations

import json
import logging
from urllib.parse import unquote

from fastmcp import FastMCP
from fastmcp.exceptions import FastMCPError, to_mcp_error
from fastmcp.prompts import Prompt
from fastmcp.prompts.base import InputRequiredPromptResult
from fastmcp.resources import Resource, ResourceContent, ResourceResult
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS, ElicitRequest, TextContent
from pydantic import PrivateAttr

from mcp.shared.exceptions import MCPError

from . import skills

# The reasons of a rendered read's refusals (PLUG-83).
ONLY_ARGUMENTS = "a prompt address takes only ?arguments="
NOT_STRINGS = "?arguments= is not a JSON object of strings"
NOT_FLAT = "it renders more than user text: get it with prompts/get"


class _Unrendered(MCPError, FastMCPError):
    """A rendered read refused: ``-32602`` ``Cannot render '<uri>': <reason>``, the
    address as sent in ``data``, logged by FastMCP at DEBUG, as a miss is (PLUG-83)."""

    def __init__(self, uri: str, reason: str) -> None:
        MCPError.__init__(
            self,
            code=INVALID_PARAMS,
            message=f"Cannot render {uri!r}: {reason}",
            data={"uri": uri},
        )
        self.log_level = logging.DEBUG


def _arguments_in(query: str) -> str | None:
    """The value of the first ``arguments=`` of ``query``, as sent; None when it holds
    anything else, an empty or a nameless part included (PLUG-83)."""
    found: str | None = None
    for part in query.split("&"):
        name, equals, value = part.partition("=")
        if name != "arguments" or not equals:
            return None
        if found is None:
            found = value
    return found


def _given(value: str) -> dict[str, str] | None:
    """The arguments ``value`` gives, percent-decoded once (a ``+`` stays one) and read
    as a JSON object of strings or nulls, less those null or ``""`` (PLUG-26); None
    for any other value."""
    try:
        data = json.loads(unquote(value))
    except (ValueError, RecursionError):  # nested past the decoder's depth
        return None
    if not isinstance(data, dict) or not all(
        v is None or isinstance(v, str) for v in data.values()
    ):
        return None
    return {k: v for k, v in data.items() if v not in (None, "")}


def _asked_for(result: InputRequiredPromptResult) -> list[str]:
    """The names a render asking for input asks for: each form's properties."""
    names: dict[str, None] = {}
    for asked in (result.input_required.input_requests or {}).values():
        if isinstance(asked, ElicitRequest):
            schema = getattr(asked.params, "requested_schema", None) or {}
            names.update(dict.fromkeys(schema.get("properties") or {}))
    return list(names)


def _internal() -> MCPError:
    """What a rendered read that broke answers, as ``prompts/get`` does (PLUG-83)."""
    return MCPError(code=INTERNAL_ERROR, message="Internal server error")


class _Rendered(Resource):
    """A prompt's address read with a query: rendered as ``prompts/get`` renders it,
    in the same request, or refused (PLUG-82, PLUG-83). Never listed, never kept."""

    _server: FastMCP = PrivateAttr()
    _prompt: Prompt = PrivateAttr()
    _sent: str = PrivateAttr()
    _query: str = PrivateAttr()

    async def _read(self) -> ResourceResult:
        sent, prompt = self._sent, self._prompt
        value = _arguments_in(self._query)
        if value is None:
            raise skills._Miss(sent, ONLY_ARGUMENTS)
        given = _given(value)
        if given is None:
            raise _Unrendered(sent, NOT_STRINGS)
        declared = [a.name for a in prompt.arguments or []]
        missing = [
            a.name for a in prompt.arguments or [] if a.required and a.name not in given
        ]
        if missing:
            raise _Unrendered(sent, f"missing {', '.join(missing)}")
        try:
            # Through the server's middleware and view, so each prompt renders in its
            # own dialect, then is prefixed (GW-7).
            result = await self._server.render_prompt(prompt.name, given)
        except (MCPError, FastMCPError) as exc:
            # What prompts/get refuses the caller is named; anything else is internal,
            # its original logged by FastMCP with the read.
            error = to_mcp_error(exc).error
            if error.code == INVALID_PARAMS:
                raise _Unrendered(sent, error.message) from None
            raise _internal() from exc
        except Exception as exc:
            raise _internal() from exc
        if isinstance(result, InputRequiredPromptResult):
            # A resource read is not interactive: the input asked for is missing.
            asked = _asked_for(result) or [n for n in declared if n not in given]
            raise _Unrendered(sent, f"missing {', '.join(asked) or 'input'}")
        texts = []
        for message in result.messages:
            if message.role != "user" or not isinstance(message.content, TextContent):
                raise _Unrendered(sent, NOT_FLAT)
            texts.append(message.content.text)
        content = ResourceContent("\n\n".join(texts), mime_type="text/markdown")
        return ResourceResult([content])
