"""CSRF-protected bank-import + categorization-suggest routes.

Route conventions mirror server/desktop/activity_mutations.py (APIRouter
prefix /api/web/v1, pydantic extra="forbid", allow_inf_nan=False on money,
_ERROR_RESPONSES, HTTPException(detail={"code", "message"})). All import
logic lives in the owning service (services/bank_import_commands.py); this
module only maps typed rejections onto the project error envelope.

The routes are registered in server/desktop/app.py via
register_activity_import_routes(api, web_current_user, require_csrf).
"""

from __future__ import annotations

from datetime import date as Date
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from services import bank_import_commands as bic
from services import commands
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (400, 401, 403, 404, 405, 409, 413, 415,
                                   422, 500)}


class ImportSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    source: str
    category: str
    subcategory: str
    confidence: float | None = None
    subcategory_source: str | None = None
    subcategory_confidence: float | None = None
    model_version: int | None = None


class ImportPreviewRow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    date: Date
    description: str
    amount: float
    currency: str
    amount_eur: float | None = None
    # No exchange rate for the day of the row: amount_eur uses the latest one.
    latest_rate: bool = False
    category: str
    subcategory: str
    suggestion: ImportSuggestion
    duplicate: bool = False
    issues: list[str] = Field(default_factory=list)


class ImportCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    importable: int
    duplicate: int
    invalid: int
    # Rows of a CSV file that are not in `rows`, because the date or the
    # amount could not be read.
    unreadable: int
    # Incoming payments. They are not in `rows` and are not imported.
    incoming: int
    # PDF rows whose original amount exceeds the per-expense limit.
    above_amount_limit: int = 0


class ImportIncomingTotal(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    currency: str
    amount: float


class ImportParseResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    format: str
    statement_currency: str
    # Where the currency comes from. With "unknown", statement_currency is only
    # a proposal (the default currency), and the user has to confirm it.
    currency_source: Literal["column", "text", "user", "unknown"]
    invert_sign: bool
    unknown_currencies: list[str] = Field(default_factory=list)
    rows: list[ImportPreviewRow] = Field(default_factory=list)
    incoming_totals: list[ImportIncomingTotal] = Field(default_factory=list)
    counts: ImportCounts


class ImportApplyRow(BaseModel):
    """One reviewed row. Deliberately permissive (no gt=0 on amount): the
    service revalidates every row and counts failures per row — the legacy
    import skips bad rows instead of failing the whole submission."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    date: Date
    description: str = Field(default="", max_length=240)
    amount: float = Field(allow_inf_nan=False)
    currency: str | None = Field(default=None, max_length=12)
    category: str | None = Field(default=None, max_length=80)
    subcategory: str | None = Field(default=None, max_length=80)


class ImportSkippedDuplicate(BaseModel):
    """A row that the preview marked as a duplicate and the user left out."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    date: Date
    description: str
    amount: float
    currency: str


class ImportApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[ImportApplyRow] = Field(min_length=1, max_length=2000)
    statement_currency: str | None = Field(default=None, min_length=1,
                                           max_length=12)
    skipped_duplicates: list[ImportSkippedDuplicate] = Field(default_factory=list)


class ImportSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    imported: int
    skipped_duplicate: int
    skipped_invalid: int
    failed: int


class ImportApplyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changed: bool
    revision: int | None = None
    affected_ids: list[str] = Field(default_factory=list, max_length=10)
    message: str | None = None
    summary: ImportSummary


class SuggestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str
    source: str
    category: str
    subcategory: str
    confidence: float | None = None
    subcategory_source: str | None = None
    subcategory_confidence: float | None = None
    model_version: int | None = None


def _reject_import(exc: Exception) -> HTTPException:
    if isinstance(exc, commands.IdempotencyConflict):
        return HTTPException(status_code=409,
                             detail={"code": "IDEMPOTENCY_KEY_REUSED",
                                     "message": str(exc)})
    if isinstance(exc, bic.ImportCommandError):
        return HTTPException(status_code=exc.status, detail=dict(exc.detail))
    if isinstance(exc, commands.CommandError):
        return HTTPException(status_code=422,
                             detail={"code": "MUTATION_REJECTED",
                                     "message": str(exc)})
    return HTTPException(status_code=500,
                         detail={"code": "IMPORT_FAILED",
                                 "message": str(exc)})


def register_activity_import_routes(
    api,
    web_current_user: Callable[..., dict[str, Any]],
    require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.post("/activity/import/parse", response_model=ImportParseResponse,
                 responses=_ERROR_RESPONSES)
    def parse_statement(
        file: UploadFile = File(...),
        statement_currency: str | None = Form(default=None),
        invert_sign: bool = Form(default=False),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> ImportParseResponse:
        # Read one byte past the cap so oversized uploads are rejected before
        # they are fully buffered.
        content = file.file.read(bic.MAX_UPLOAD_BYTES + 1)
        try:
            preview = bic.preview_bank_import(
                int(user["user_id"]), file.filename or "", content,
                statement_currency=statement_currency,
                invert_sign=invert_sign)
        except (bic.ImportCommandError, commands.CommandError) as exc:
            raise _reject_import(exc) from exc
        finally:
            file.file.close()
        return ImportParseResponse(**preview)

    @router.post("/activity/import/apply", response_model=ImportApplyResponse,
                 responses=_ERROR_RESPONSES)
    def apply_statement(
        body: ImportApplyRequest,
        idempotency_key: str | None = Header(default=None,
                                             alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> ImportApplyResponse:
        if not idempotency_key or not idempotency_key.strip():
            raise HTTPException(
                status_code=400,
                detail={"code": "IDEMPOTENCY_KEY_REQUIRED",
                        "message": "Idempotency-Key header is required for imports."})
        try:
            result = bic.apply_bank_import(
                int(user["user_id"]),
                [row.model_dump() for row in body.rows],
                idempotency_key=idempotency_key,
                statement_currency=body.statement_currency,
                skipped_duplicates=[row.model_dump() for row in body.skipped_duplicates],
            )
        except (bic.ImportCommandError, commands.CommandError) as exc:
            raise _reject_import(exc) from exc
        return ImportApplyResponse(**result)

    @router.get("/activity/categorization/suggest",
                response_model=SuggestResponse, responses=_ERROR_RESPONSES)
    def suggest_categorization(
        description: str = Query(min_length=1, max_length=240),
        user: dict[str, Any] = Depends(web_current_user),
    ) -> SuggestResponse:
        try:
            suggestion = bic.suggest_category(int(user["user_id"]), description)
        except (bic.ImportCommandError, commands.CommandError) as exc:
            raise _reject_import(exc) from exc
        return SuggestResponse(**suggestion)

    api.include_router(router)
