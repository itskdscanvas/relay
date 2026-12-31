"""Turns every error into one JSON shape: RFC 9457 problem details."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from relay.core.errors import AppError, FieldError

MEDIA_TYPE = "application/problem+json"
API_PREFIX = "/api/"

type PageRenderer = Callable[[Request, int], Awaitable[Response]]


class ProblemField(BaseModel):
    field: str
    message: str


class Problem(BaseModel):
    """RFC 9457 problem details, with a stable `code` and the request ID as extensions."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    code: str
    request_id: str
    errors: list[ProblemField] = []


# Documents the shared error body in the OpenAPI schema.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": {
        "description": "The request was refused.",
        "content": {MEDIA_TYPE: {"schema": Problem.model_json_schema()}},
    },
}


def request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", "")
    return value if isinstance(value, str) else ""


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str,
    errors: Sequence[FieldError] = (),
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    problem = Problem(
        title=HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        code=code,
        request_id=request_id(request),
        errors=[ProblemField(field=e.field, message=e.message) for e in errors],
    )
    return JSONResponse(
        problem.model_dump(), status_code=status, headers=headers, media_type=MEDIA_TYPE
    )


def _location(parts: Sequence[object]) -> str:
    # Drop the leading "body" / "query" marker: callers care about their own field names.
    path = ".".join(str(part) for part in (parts[1:] if len(parts) > 1 else parts))
    # A rejected field name comes from the caller and may not be encodable.
    return path.encode(errors="replace").decode()


def _wants_page(request: Request) -> bool:
    """Browsers get a page outside the API. Everything else gets problem details."""
    accepts_html = "text/html" in request.headers.get("accept", "")
    return accepts_html and not request.url.path.startswith(API_PREFIX)


def install_error_handlers(app: FastAPI, render_page: PageRenderer | None = None) -> None:
    """Register the handlers. `render_page` draws errors for browser pages outside the API."""

    async def on_app_error(request: Request, error: Exception) -> Response:
        assert isinstance(error, AppError)  # noqa: S101
        if render_page is not None and _wants_page(request):
            return await render_page(request, error.status)
        return problem_response(
            request,
            status=error.status,
            code=error.code,
            detail=error.detail,
            errors=error.errors,
            headers=error.headers,
        )

    async def on_invalid_request(request: Request, error: Exception) -> Response:
        assert isinstance(error, RequestValidationError)  # noqa: S101
        if render_page is not None and _wants_page(request):
            return await render_page(request, 422)
        # Only the location and message are used. The rejected input may be a password.
        errors = [FieldError(_location(e["loc"]), e["msg"]) for e in error.errors()]
        return problem_response(
            request,
            status=422,
            code="validation-failed",
            detail="Some fields need your attention.",
            errors=errors,
        )

    async def on_http_exception(request: Request, error: Exception) -> Response:
        assert isinstance(error, HTTPException)  # noqa: S101
        if render_page is not None and _wants_page(request):
            return await render_page(request, error.status_code)
        phrase = HTTPStatus(error.status_code).phrase
        return problem_response(
            request,
            status=error.status_code,
            code=phrase.lower().replace(" ", "-"),
            detail=error.detail,
            headers=error.headers,
        )

    async def on_unexpected_error(request: Request, _error: Exception) -> Response:
        if render_page is not None and _wants_page(request):
            return await render_page(request, 500)
        return problem_response(
            request,
            status=500,
            code="internal-error",
            detail="Something went wrong on our side.",
        )

    app.add_exception_handler(AppError, on_app_error)
    app.add_exception_handler(RequestValidationError, on_invalid_request)
    app.add_exception_handler(HTTPException, on_http_exception)
    app.state.on_unexpected_error = on_unexpected_error
