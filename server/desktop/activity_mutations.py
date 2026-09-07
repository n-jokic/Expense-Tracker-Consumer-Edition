"""CSRF-protected Activity mutations backed by the command services."""

from __future__ import annotations

from datetime import date as Date
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services import commands
from services.undo import consumed_for_user, execute_undo, get_token
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 403, 404, 405, 409, 422, 500)}


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str = Field(min_length=1, max_length=240)
    amount_eur: float = Field(gt=0, le=1_000_000)
    category: str = Field(default="Other", max_length=80)
    subcategory: str = Field(default="", max_length=80)
    date: Date | None = None
    notes: str = Field(default="", max_length=1000)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    amount: float | None = Field(default=None, gt=0, le=1_000_000)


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
    return MutationResponse(
        changed=bool(result.changed),
        revision=result.revision,
        affected_ids=list(result.affected_ids),
        undo_token=getattr(token, "token_id", None),
        message=message,
    )


def _reject_command(exc: Exception) -> HTTPException:
    if isinstance(exc, commands.IdempotencyConflict):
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
            )
        except commands.CommandError as exc:
            raise _reject_command(exc) from exc
        return _response(result, "Expense added.")

    @router.patch("/activity/expenses/{expense_id}", response_model=MutationResponse,
                  responses=_ERROR_RESPONSES)
    def update_expense(
        expense_id: str,
        body: ExpensePatch,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.update_expense(
                int(user["user_id"]), expense_id,
                body.model_dump(exclude_unset=True), via="desktop",
                idempotency_key=idempotency_key,
            )
        except commands.CommandError as exc:
            raise _reject_command(exc) from exc
        return _response(result, "Expense updated." if result.changed else None)

    @router.delete("/activity/expenses/{expense_id}", response_model=MutationResponse,
                   responses=_ERROR_RESPONSES)
    def delete_expense(
        expense_id: str,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> MutationResponse:
        try:
            result = commands.delete_expense(int(user["user_id"]), expense_id,
                                              via="desktop",
                                              idempotency_key=idempotency_key)
        except commands.CommandError as exc:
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
