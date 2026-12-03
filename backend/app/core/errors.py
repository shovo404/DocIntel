from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    """Base structured application error matching {code, message, details}."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: Optional[Any] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def format_error_body(code: str, message: str, details: Optional[Any] = None) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "details": details,
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers producing structured JSON errors."""

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=format_error_body(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
            body = format_error_body(
                str(exc.detail["code"]),
                str(exc.detail["message"]),
                exc.detail.get("details"),
            )
        else:
            body = format_error_body(
                f"HTTP_{exc.status_code}",
                str(exc.detail) if exc.detail else "Request failed",
                None,
            )
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Strip raw `input`/`ctx` payloads: they can contain bytes and other
        # non-JSON-serializable values, which would otherwise turn a 422 into a 500.
        safe_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=format_error_body(
                "VALIDATION_ERROR",
                "Request validation failed",
                safe_errors,
            ),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=format_error_body(
                "INTERNAL_SERVER_ERROR",
                "An unexpected error occurred",
                {"type": type(exc).__name__},
            ),
        )
