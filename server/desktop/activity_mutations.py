"""CSRF-protected Activity mutations backed by the command services."""

from __future__ import annotations

from datetime import date as Date
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services import commands
from services.plan_commands import PlanCommandError
from services.undo import consumed_for_user, execute_undo, get_token
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 403, 404, 405, 409, 422, 500)}
_CHANGE_ERRORS = {**_ERROR_RESPONSES, 428: {"model": ErrorResponse}}
_IF_MATCH = Header(default=None, alias="If-Match")


class ExpenseSuggestion(BaseModel):
    """The category guess that the user saw before saving."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    source: str = Field(max_length=40)
    category: str = Field(max_length=80)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ExpenseCreate(BaseModel):
    """Send ``amount`` with ``currency``; the server converts to EUR. A given
    ``amount_eur`` must match that conversion."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str = Field(min_length=1, max_length=240)
    amount_eur: float | None = Field(default=None, gt=0, le=1_000_000)
    category: str = Field(default="Other", max_length=80)
    subcategory: str = Field(default="", max_length=80)
    date: Date | None = None
    notes: str = Field(default="", max_length=1000)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    amount: float | None = Field(default=None, gt=0, le=1_000_000)
    recurring: bool = False
    reject_duplicate: bool = False
    suggestion: ExpenseSuggestion | None = None


class ExpensePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str | None = Field(default=None, min_length=1, max_length=240)
    amount_eur: float | None = Field(default=None, gt=0, le=1_000_000)
    category: str | None = Field(default=None, max_length=80)
    subcategory: str | None = Field(default=None, max_length=80)
    date: Date | None = None
    notes: str | None = Field(default=None, max_length=1000)
    currency: str | None = Field(default=None, min_length=1, max_length=12)
    amount: float | None = Field(default=None, gt=0, le=1_000_000)


class TrashItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    revision: str = Field(min_length=1, max_length=128)


class TrashRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[TrashItem] = Field(min_length=1, max_length=100)


class UndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_id: str = Field(min_length=1, max_length=64)


class MutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changed: bool
    revision: int | None = None
    affected_ids: list[str] = Field(default_factory=list, max_length=10)
    undo_token: str | None = None
    message: str | None = None


def _response(result: Any, message: str | None = None) -> MutationResponse:
    token = getattr(result, "undo_token", None)
    if message and getattr(result, "note", None):
        message = f"{message} {result.note}"
    return MutationResponse(
        changed=bool(result.changed),
        revision=result.revision,
        affected_ids=list(result.affected_ids),
        undo_token=getattr(token, "token_id", None),
        message=message,
    )


def _require_revision(if_match: str | None) -> str:
    if if_match is None:
        raise HTTPException(status_code=428, detail={
            "code": "ACTIVITY_REVISION_REQUIRED",
            "message": "If-Match revision is required"})
    return if_match


def _reject_command(exc: Exception) -> HTTPException:
    if isinstance(exc, PlanCommandError):  # from the shared revision check
        return HTTPException(status_code=exc.status, detail=exc.detail)
    if isinstance(exc, commands.DuplicateExpense):
        code = "DUPLICATE_EXPENSE"
        status = 409
    elif isinstance(exc, commands.IdempotencyConflict):
        code = "IDEMPOTENCY_KEY_REUSED"
        status = 409
    elif isinstance(exc, commands.UndoConflict):
        code = "UNDO_CONFLICT"
        status = 409
    else:
        code = "MUTATION_REJECTED"
        status = 422
    return HTTPException(status_code=status,
                         detail={"code": code, "message": str(exc)})


def register_activity_mutation_routes(
    api,
    require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.post("/activity/expenses", response_model=MutationResponse,
                 responses=_ERROR_RESPONSES)
    def create_expense(
        body: ExpenseCreate,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.add_expense(
                int(user["user_id"]),
                description=body.description,
                amount_eur=body.amount_eur,
                category=body.category,
                subcategory=body.subcategory,
                date=body.date,
                notes=body.notes,
                currency=body.currency,
                amount=body.amount,
                via="desktop",
                idempotency_key=idempotency_key,
                recurring=body.recurring,
                reject_duplicate=body.reject_duplicate,
                suggestion=(body.suggestion.model_dump()
                            if body.suggestion else None),
            )
        except commands.CommandError as exc:
            raise _reject_command(exc) from exc
        return _response(result, (
            "Expense and recurring template saved. Undo removes only the "
            "expense." if body.recurring else "Expense added."))

    @router.post("/activity/expenses/trash", response_model=MutationResponse,
                 responses=_ERROR_RESPONSES)
    def trash_expenses(
        body: TrashRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.trash_expenses(
                int(user["user_id"]),
                [item.model_dump() for item in body.items],
                idempotency_key=idempotency_key)
        except (commands.CommandError, PlanCommandError) as exc:
            raise _reject_command(exc) from exc
        return MutationResponse(
            changed=result.changed, revision=result.revision,
            affected_ids=list(result.affected_ids)[:10],
            message=f"{len(result.affected_ids)} expense(s) moved to the "
                    "trash. You can restore them below.")

    @router.post("/activity/expenses/{expense_id}/restore",
                 response_model=MutationResponse, responses=_CHANGE_ERRORS)
    def restore_expense(
        expense_id: str,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.restore_expense(
                int(user["user_id"]), expense_id, via="desktop",
                if_match=_require_revision(if_match),
                idempotency_key=idempotency_key)
        except (commands.CommandError, PlanCommandError) as exc:
            raise _reject_command(exc) from exc
        return _response(result, "Expense restored." if result.changed else None)

    @router.patch("/activity/expenses/{expense_id}", response_model=MutationResponse,
                  responses=_CHANGE_ERRORS)
    def update_expense(
        expense_id: str,
        body: ExpensePatch,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.update_expense(
                int(user["user_id"]), expense_id,
                body.model_dump(exclude_unset=True), via="desktop",
                idempotency_key=idempotency_key,
                if_match=_require_revision(if_match),
            )
        except (commands.CommandError, PlanCommandError) as exc:
            raise _reject_command(exc) from exc
        return _response(result, "Expense updated." if result.changed else None)

    @router.delete("/activity/expenses/{expense_id}", response_model=MutationResponse,
                   responses=_CHANGE_ERRORS)
    def delete_expense(
        expense_id: str,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.delete_expense(int(user["user_id"]), expense_id,
                                              via="desktop",
                                              idempotency_key=idempotency_key,
                                              if_match=_require_revision(if_match))
        except (commands.CommandError, PlanCommandError) as exc:
            raise _reject_command(exc) from exc
        return _response(result, "Expense deleted." if result.changed else None)

    @router.post("/activity/undo", response_model=MutationResponse,
                 responses=_ERROR_RESPONSES)
    def undo_expense(
        body: UndoRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        token = get_token(body.token_id)
        if token is None and idempotency_key is not None:
            replay = execute_undo(
                body.token_id, idempotency_key=idempotency_key,
                actor_id=int(user["user_id"]))
            if replay.ok:
                return MutationResponse(changed=replay.changed,
                                         revision=replay.revision,
                                         message=replay.message)
            if replay.code in {"IDEMPOTENCY_CONFLICT", "IDEMPOTENCY_INVALID"}:
                raise HTTPException(
                    status_code=409,
                    detail={"code": replay.code, "message": replay.message})
        if token is None and consumed_for_user(
                body.token_id, int(user["user_id"])):
            raise HTTPException(
                status_code=409,
                detail={"code": "UNDO_USED",
                        "message": "This undo action was already used."})
        if token is None or int((token.inverse_args or {}).get("user_id", -1)) != int(user["user_id"]):
            raise HTTPException(status_code=404,
                                detail={"code": "UNDO_NOT_FOUND", "message": "Undo offer not found"})
        result = execute_undo(body.token_id, idempotency_key=idempotency_key,
                              actor_id=int(user["user_id"]))
        if not result.ok:
            raise HTTPException(
                status_code=409,
                detail={"code": result.code or "UNDO_FAILED",
                        "message": result.message or "Undo could not be applied."})
        return MutationResponse(changed=result.changed, revision=result.revision,
                                message=result.message)

    api.include_router(router)
