"""Centralized exception handling.

Every error response keeps FastAPI's ``detail`` key (which existing clients
read) and adds a structured ``error`` object:

    {"detail": "...", "error": {"code": "...", "message": "...", "request_id": "..."}}

Stack traces, exception messages from libraries, prompts and credentials
are logged server-side only and never returned to the client.
"""
import logging
from dataclasses import dataclass, field

import openai
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from langgraph.errors import (
    EmptyInputError,
    GraphRecursionError,
    InvalidUpdateError,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import request_id_var
from app.core.metrics import metrics
from app.core.retry import is_transient_db_error

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"


# ---------------------------------------------------------------------------
# Application exceptions
# ---------------------------------------------------------------------------
class AppError(Exception):
    status_code = 500
    code = "internal_error"
    message = "An unexpected error occurred."

    def __init__(self, message: str | None = None, *, headers: dict | None = None):
        self.message = message or self.message
        self.headers = headers or {}
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    message = "The requested resource was not found."


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    message = "The request conflicts with the current state of the resource."


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"
    message = "The request body is too large."


class CheckpointConflictError(ConflictError):
    """A new trial's thread ID already has saved LangGraph state."""
    code = "checkpoint_conflict"
    message = (
        "Saved courtroom state already exists for this trial ID, so the trial "
        "was not created. The leftover checkpoint must be resolved by an operator."
    )


class CheckpointStoreUnavailableError(AppError):
    """The checkpoint database could not be inspected."""
    status_code = 503
    code = "checkpoint_store_unavailable"
    message = "The courtroom state store is unavailable. Please try again later."


class TrialRequestError(ValueError):
    """A trial request rejected because of the trial's state (client error).

    Routes translate only this exception into their 400 responses. Other
    ValueErrors raised while a trial runs (for example pydantic validation of
    model output or LangChain output-parsing errors) are internal failures and
    reach the central handler, which returns a generic error. It subclasses
    ValueError so existing callers that catch ValueError keep working.
    """


class LLMTokenLimitError(AppError):
    """Raised before calling the provider when a request is too large."""
    status_code = 422
    code = "llm_token_limit_exceeded"
    message = "The request is too large for the configured AI model limits."


# ---------------------------------------------------------------------------
# Classification of library exceptions
# ---------------------------------------------------------------------------
@dataclass
class ErrorInfo:
    status_code: int
    code: str
    message: str
    headers: dict = field(default_factory=dict)
    # Expected errors are logged without a stack trace.
    expected: bool = False


def _retry_after_from(exc: openai.APIStatusError, default: int) -> str:
    try:
        value = exc.response.headers.get("retry-after")
        if value is not None:
            return str(max(1, int(float(value))))
    except Exception:
        pass
    return str(default)


def classify_exception(exc: BaseException) -> ErrorInfo:
    """Map an exception to a safe, client-facing error description."""
    if isinstance(exc, AppError):
        return ErrorInfo(exc.status_code, exc.code, exc.message, dict(exc.headers), True)

    # --- LLM provider errors (raised by the OpenAI SDK through LangChain) ---
    if isinstance(exc, openai.RateLimitError):
        return ErrorInfo(
            503, "llm_rate_limited",
            "The AI provider is rate limiting requests. Please try again shortly.",
            {"Retry-After": _retry_after_from(exc, 30)},
        )
    if isinstance(exc, openai.APITimeoutError):
        return ErrorInfo(504, "llm_timeout", "The AI provider did not respond in time.")
    if isinstance(exc, openai.APIConnectionError):
        return ErrorInfo(
            503, "llm_unavailable", "The AI provider is currently unreachable.",
            {"Retry-After": "30"},
        )
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return ErrorInfo(
            502, "llm_provider_configuration_error",
            "The AI provider rejected the server's configuration.",
        )
    if isinstance(exc, openai.BadRequestError):
        if getattr(exc, "code", None) == "context_length_exceeded":
            return ErrorInfo(
                422, "llm_token_limit_exceeded",
                "The request exceeds the AI model's context length.",
            )
        return ErrorInfo(502, "llm_request_rejected", "The AI provider rejected the request.")
    if isinstance(exc, openai.APIError):
        return ErrorInfo(502, "llm_provider_error", "The AI provider returned an error.")

    # --- LangGraph execution errors ---
    if isinstance(exc, (GraphRecursionError, InvalidUpdateError, EmptyInputError)):
        return ErrorInfo(500, "trial_execution_error", "The courtroom workflow failed to execute.")

    # --- Database errors ---
    if is_transient_db_error(exc):
        return ErrorInfo(
            503, "database_busy", "The database is busy. Please retry the request.",
            {"Retry-After": "1"},
        )
    if isinstance(exc, IntegrityError):
        return ErrorInfo(409, "conflict", "The request conflicts with existing data.")
    if isinstance(exc, SQLAlchemyError):
        return ErrorInfo(500, "database_error", "A database error occurred.")

    return ErrorInfo(500, "internal_error", "An unexpected error occurred.")


# ---------------------------------------------------------------------------
# Response construction and handlers
# ---------------------------------------------------------------------------
def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_var.get()


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    *,
    detail=None,
    headers: dict | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    response_headers = dict(headers or {})
    if request_id:
        response_headers[REQUEST_ID_HEADER] = request_id

    if status_code >= 400:
        metrics.inc("api_errors", status=status_code, code=code)

    return JSONResponse(
        status_code=status_code,
        content={
            "detail": message if detail is None else detail,
            "error": {"code": code, "message": message, "request_id": request_id},
        },
        headers=response_headers,
    )


_HTTP_CODES = {
    400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
    405: "method_not_allowed", 409: "conflict", 413: "payload_too_large",
    422: "unprocessable_entity", 429: "too_many_requests", 500: "internal_error",
    502: "bad_gateway", 503: "service_unavailable", 504: "gateway_timeout",
}


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    message = detail if isinstance(detail, str) else "Request failed."
    return error_response(
        request, exc.status_code, _HTTP_CODES.get(exc.status_code, "http_error"),
        message, detail=detail, headers=getattr(exc, "headers", None),
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # Same ``detail`` list FastAPI returns by default.
    return error_response(
        request, 422, "validation_error", "Request validation failed.",
        detail=jsonable_encoder(exc.errors()),
    )


async def unhandled_exception_handler(request: Request, exc: Exception):
    info = classify_exception(exc)

    log = logger.warning if info.expected or info.status_code < 500 else logger.error
    log(
        "%s %s failed: %s (%s -> %s)",
        request.method, request.url.path, type(exc).__name__, info.code, info.status_code,
        exc_info=None if info.expected else exc,
    )

    return error_response(
        request, info.status_code, info.code, info.message, headers=info.headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    for exc_type in (
        AppError, SQLAlchemyError, openai.APIError,
        GraphRecursionError, InvalidUpdateError, EmptyInputError,
    ):
        app.add_exception_handler(exc_type, unhandled_exception_handler)
    # Anything else: generic 500 (handled by Starlette's ServerErrorMiddleware).
    app.add_exception_handler(Exception, unhandled_exception_handler)
