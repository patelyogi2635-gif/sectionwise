from enum import StrEnum

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger()


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    NOT_FOUND = "not_found"
    ADMIN_KEY_WRONG = "admin_key_wrong"
    ACT_NOT_FOUND = "act_not_found"
    SECTION_NOT_FOUND = "section_not_found"
    SECTION_NOT_IN_FORCE = "section_not_in_force"
    DATABASE_UNAVAILABLE = "database_unavailable"
    MODEL_LIMIT_REACHED = "model_limit_reached"
    MODEL_UNAVAILABLE = "model_unavailable"
    REQUEST_FAILED = "request_failed"
    INTERNAL_ERROR = "internal_error"


DEFAULTS: dict[ErrorCode, tuple[int, str]] = {
    ErrorCode.INVALID_REQUEST: (422, "The request is not valid."),
    ErrorCode.NOT_FOUND: (404, "Not found."),
    ErrorCode.ADMIN_KEY_WRONG: (401, "The admin key is missing or wrong."),
    ErrorCode.ACT_NOT_FOUND: (404, "This act is not loaded."),
    ErrorCode.SECTION_NOT_FOUND: (404, "This act has no section with this number."),
    ErrorCode.SECTION_NOT_IN_FORCE: (404, "This section was not in force on this date."),
    ErrorCode.DATABASE_UNAVAILABLE: (503, "The law database is not available. Try again soon."),
    ErrorCode.MODEL_LIMIT_REACHED: (503, "The limit of a model service is reached. Try later."),
    ErrorCode.MODEL_UNAVAILABLE: (503, "A model service is not available. Try again soon."),
    ErrorCode.REQUEST_FAILED: (400, "The request could not be completed."),
    ErrorCode.INTERNAL_ERROR: (500, "Something went wrong."),
}


def app_error(
    code: ErrorCode, message: str | None = None, headers: dict[str, str] | None = None
) -> HTTPException:
    """Build the exception for an expected failure.

    Args:
        code: The error code. It decides the HTTP status.
        message: A safe message for the user. The default for the code is used if missing.
        headers: Extra response headers, such as Retry-After.

    Returns:
        An HTTPException to raise.
    """
    status, default = DEFAULTS[code]
    detail = {"code": code.value, "message": message or default}
    return HTTPException(status_code=status, detail=detail, headers=headers)


def request_id_of(request: Request) -> str:
    """Read the request ID that the middleware stored."""
    return getattr(request.state, "request_id", "")


def _response(
    request: Request, status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    """Build the one error shape used everywhere."""
    request_id = request_id_of(request)
    return JSONResponse(
        {"code": code, "message": message, "request_id": request_id},
        status_code=status,
        headers=headers,
    )


async def handle_http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    """Turn any HTTPException into the standard error shape."""
    headers = dict(error.headers) if error.headers else None
    if isinstance(error.detail, dict) and {"code", "message"} <= error.detail.keys():
        code, message = error.detail["code"], error.detail["message"]
    elif error.status_code == 404:
        code, message = ErrorCode.NOT_FOUND.value, DEFAULTS[ErrorCode.NOT_FOUND][1]
    else:
        code, message = ErrorCode.REQUEST_FAILED.value, DEFAULTS[ErrorCode.REQUEST_FAILED][1]
    return _response(request, error.status_code, code, message, headers)


async def handle_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    """Name the wrong fields without repeating what the user sent."""
    fields = sorted({".".join(str(part) for part in item["loc"][1:]) for item in error.errors()})
    names = ", ".join(field for field in fields if field)
    status, default = DEFAULTS[ErrorCode.INVALID_REQUEST]
    message = f"{default} Check: {names}." if names else default
    return _response(request, status, ErrorCode.INVALID_REQUEST.value, message)


async def handle_database_error(request: Request, error: PyMongoError) -> JSONResponse:
    """Log the type of a database error and tell the user that nothing can be proved now."""
    log.error("database_error", error_type=type(error).__name__, request_id=request_id_of(request))
    status, message = DEFAULTS[ErrorCode.DATABASE_UNAVAILABLE]
    return _response(request, status, ErrorCode.DATABASE_UNAVAILABLE.value, message)


async def handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    """Log the type of an unexpected error and return a plain message."""
    request_id = request_id_of(request)
    log.error("unexpected_error", error_type=type(error).__name__, request_id=request_id)
    status, message = DEFAULTS[ErrorCode.INTERNAL_ERROR]
    headers = {"X-Request-ID": request_id}
    return _response(request, status, ErrorCode.INTERNAL_ERROR.value, message, headers)


def add_error_handlers(app: FastAPI) -> None:
    """Register the handlers on the app."""
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(PyMongoError, handle_database_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
