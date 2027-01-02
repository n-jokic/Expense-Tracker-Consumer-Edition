"""Export, backup, inbox and email settings for the desktop client (NJO-14).

Thin handlers over services/data_commands.py. The three forms need their own
``revision`` as If-Match. A stored token or password never leaves the server.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_responses
from services import data_commands
from .activity_mutations import MutationResponse
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _READ_ERRORS,
                           _WRITE_ERRORS, _response)

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ExportTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    rows: int


class GithubBackup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    repo: str
    retention_days: int
    token_set: bool
    running: bool
    last_at: datetime | None  # local time of this PC
    last_status: str | None
    last_error: str | None
    revision: str


class Inbox(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str
    user: str
    password_set: bool
    revision: str


class EmailAlerts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    alert_email: str
    host: str
    port: int
    user: str
    password_set: bool
    reminder_days: int
    weekly_summary: bool
    revision: str


class DataSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exports: list[ExportTable]
    last_backup: str | None
    last_backup_error: str | None  # local time of this PC and the reason
    github: GithubBackup
    inbox: Inbox
    email: EmailAlerts


class GithubInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    repo: str = Field(max_length=200)
    retention_days: int = Field(ge=1, le=90)
    token: str | None = Field(default=None, max_length=4096)


class InboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(max_length=255)
    user: str = Field(max_length=320)
    password: str | None = Field(default=None, max_length=4096)


class EmailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    alert_email: str = Field(max_length=320)
    host: str = Field(max_length=255)
    port: int = Field(ge=1, le=65535)
    user: str = Field(max_length=320)
    password: str | None = Field(default=None, max_length=4096)
    reminder_days: int = Field(ge=0, le=14)
    weekly_summary: bool


def _download(content: bytes, media_type: str, filename: str) -> Response:
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store"})


def register_data_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/data", tags=["data"])

    @router.get("", response_model=DataSettings, responses=_READ_ERRORS)
    def data(user: dict[str, Any] = Depends(current_user)):
        return data_commands.data_view(int(user["user_id"]))

    @router.get("/export.zip", responses=_READ_ERRORS, response_class=Response)
    def export_all(user: dict[str, Any] = Depends(current_user)):
        return _download(data_commands.export_zip(int(user["user_id"])),
                         "application/zip", "expense_tracker_export.zip")

    @router.get("/exports/{name}", responses=_READ_ERRORS,
                response_class=Response)
    def export_table(name: str, user: dict[str, Any] = Depends(current_user)):
        content = data_commands.export_xlsx(int(user["user_id"]), name)
        return _download(content, _XLSX, f"{name}_export.xlsx")

    @router.post("/backup", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def backup(idempotency_key: str | None = _KEY,
               user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.backup_now(
            int(user["user_id"]), idempotency_key=idempotency_key))

    @router.post("/github", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_github(body: GithubInput, if_match: str | None = _IF_MATCH,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.save_github(
            int(user["user_id"]), **body.model_dump(), if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/github/run", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def run_github(idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.github_backup_now(
            int(user["user_id"]), idempotency_key=idempotency_key))

    @router.post("/inbox", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_inbox(body: InboxInput, if_match: str | None = _IF_MATCH,
                   idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.save_inbox(
            int(user["user_id"]), **body.model_dump(), if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/email", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_email(body: EmailInput, if_match: str | None = _IF_MATCH,
                   idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.save_email(
            int(user["user_id"]), **body.model_dump(), if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/email/test", response_model=MutationResponse,
                 responses={**_CREATE_ERRORS, **error_responses(502)})
    def test_email(idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(data_commands.send_test_email(
            int(user["user_id"]), idempotency_key=idempotency_key))

    api.include_router(router)
