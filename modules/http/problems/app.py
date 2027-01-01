"""FastAPI's app with one form for every error: ours, its own, and a bug.

FastAPI's own 422 and ``HTTPException`` are put in that form too. Otherwise one status
would have two bodies, and a client would have to know which of the two it got.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.utils import is_body_allowed_for_status_code
from starlette.exceptions import HTTPException
from starlette.responses import Response

from kubed.core.errors import Invalid

from ..serving.assembling import Assembling
from .edge import STATUSES, Problems, asked, log
from .problem import MEDIA_TYPE, ProblemDetails, problem

_SCHEMAS = "#/components/schemas/"


def answers_with(description: str) -> dict[str, Any]:
    """A problem, as the document has it."""
    schema = {"$ref": f"{_SCHEMAS}ProblemDetails"}
    return {"description": description, "content": {MEDIA_TYPE: {"schema": schema}}}


def with_problems(options: dict[str, Any]) -> Assembling:
    """``FastAPI(**options)``, which answers every error with a problem. What the
    options have for an error goes before that."""
    statuses = dict(STATUSES)
    handlers = {
        HTTPException: _http_exception,
        RequestValidationError: _wrong_request,
        **(options.get("exception_handlers") or {}),
    }
    # What FastAPI says of a 422 is left out where there is a default, which has it.
    any_error = answers_with("It failed. The problem says why")
    responses = {"default": any_error, **(options.get("responses") or {})}
    app = FastAPI(**{**options, "exception_handlers": handlers, "responses": responses})
    app.add_middleware(Problems, statuses=statuses)
    _document(app)
    return Assembling(app, statuses)


async def _http_exception(request: Request, error: Any) -> Response:
    """One whose detail is more than a text has a form of its author's, and keeps it.
    One that came while something shared was built isn't about who asked: it's a bug."""
    if getattr(error, "building", None):
        raise error
    if error.status_code >= 500:
        said = "%s was answered with %d: %s"
        log.error(said, asked(request.scope), error.status_code, error.detail)
    text = isinstance(error.detail, str)
    if not text or not is_body_allowed_for_status_code(error.status_code):
        return await http_exception_handler(request, error)
    return problem(error.status_code, error.detail, headers=error.headers)


async def _wrong_request(request: Request, error: Any) -> Response:
    """Without what was sent: whoever asked has that, and it can be a password."""
    wrong = [{k: each[k] for k in ("type", "loc", "msg")} for each in error.errors()]
    said = [f"{'.'.join(map(str, each['loc']))}: {each['msg']}" for each in wrong]
    return problem(422, "; ".join(said), code=Invalid.code, errors=wrong)


def _document(app: FastAPI) -> None:
    """Puts the schema of a problem in the document, as FastAPI's guide says to."""
    its = app.openapi

    def openapi() -> dict[str, Any]:
        document = its()
        schema = ProblemDetails.model_json_schema(ref_template=f"{_SCHEMAS}{{model}}")
        schemas = document.setdefault("components", {}).setdefault("schemas", {})
        parts = schema.pop("$defs", {})
        for name, each in {**parts, "ProblemDetails": schema}.items():
            schemas.setdefault(name, each)
        return document

    app.openapi = openapi  # type: ignore[method-assign]
