"""
domain/errors.py — the project API error envelope (one contract, all surfaces).

AGENTS.md law: "All errors use the project API error schema. No ad-hoc error
shapes." Every API failure responds
    {"error": {"code": "...", "message": "...", "details": {...}|null}}
Both FastAPI apps (server/desktop/app.py and the sync api.py) register the
exception handlers below and reference these exact models, so the OpenAPI
schemas cannot drift apart.

HTTPException handlers pass a dict detail of the form {"code", "message",
["details"]} through verbatim; anything else falls back to a stable code by
status. A plain-string detail is therefore surfaced as HTTP_ERROR — raise
with a structured detail when the code matters to the client.
"""

from __future__ import annotations

from typing import Any

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

__all__ = [
    "APIError",
    "ErrorResponse",
    "error_payload",
    "error_responses",
    "http_error",
    "validation_error",
    "unexpected_error",
]


class APIError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error: APIError


def error_payload(code: str, message: str, details: Any | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def error_responses(*status_codes: int) -> dict[int, dict]:
    return {status: {"model": ErrorResponse} for status in status_codes}


def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict) and "code" in detail and "message" in detail:
        return JSONResponse(status_code=exc.status_code, content=error_payload(
            detail["code"], detail["message"], detail.get("details")))
    defaults = {
        404: ("ROUTE_NOT_FOUND", "Route not found"),
        405: ("METHOD_NOT_ALLOWED", "Method not allowed"),
    }
    code, message = defaults.get(exc.status_code, ("HTTP_ERROR", "Request failed"))
    return JSONResponse(status_code=exc.status_code, content=error_payload(code, message))


def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [{key: error[key] for key in ("loc", "type", "msg") if key in error}
               for error in exc.errors()]
    return JSONResponse(status_code=422, content=error_payload(
        "VALIDATION_ERROR", "Request validation failed", details))


def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500,
                        content=error_payload("INTERNAL_ERROR", "Internal server error"))
