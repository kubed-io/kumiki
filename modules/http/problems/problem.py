"""The answer to a request that failed."""

from __future__ import annotations

from collections.abc import Mapping
from http.client import responses
from typing import Any

from pydantic import BaseModel, Field
from starlette.responses import Response

MEDIA_TYPE = "application/problem+json"


class InvalidPart(BaseModel):
    """A part of a request that is wrong."""

    type: str
    loc: list[str | int] = Field(description="Where it is, from body, query or path on")
    msg: str


class ProblemDetails(BaseModel):
    """Why a request failed (RFC 9457)."""

    title: str = Field(description="What the status means")
    status: int
    detail: str | None = Field(None, description="What was wrong this time")
    code: str | None = Field(None, description="The kind of error, for a program")
    errors: list[InvalidPart] | None = Field(
        None, description="Each part of the request that is wrong"
    )


def problem(
    status: int,
    detail: str | None = None,
    *,
    headers: Mapping[str, str] | None = None,
    **more: Any,
) -> Response:
    title = responses.get(status, "Error")
    made = ProblemDetails(title=title, status=status, detail=detail, **more)
    text = made.model_dump_json(exclude_none=True)
    return Response(text, status, headers, MEDIA_TYPE)
