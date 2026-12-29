"""Income page of the native desktop client (NJO-12).

Thin handlers over services/income_commands.py, which owns validation,
idempotency and revisions. Every mutation is CSRF-guarded and accepts an
Idempotency-Key. Every edit, delete and restore of stored data also requires
the ``revision`` that the GET returned as If-Match (428 without it, 409
INCOME_REVISION_CONFLICT when stale). Logging income and adding a card create
new data, so they have no revision to check.
"""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_responses
from services import income_commands
from .home_activity import _period

_READ_ERRORS = error_responses(401, 404, 405, 422, 500)
_CREATE_ERRORS = error_responses(400, 401, 403, 404, 405, 409, 422, 500)
_EDIT_ERRORS = error_responses(400, 401, 403, 404, 405, 409, 422, 428, 500)

_Money = Annotated[float, Field(ge=0, le=1_000_000, allow_inf_nan=False)]
_Currency = Annotated[str, Field(min_length=1, max_length=12)]
_Type = Annotated[str, Field(min_length=1, max_length=40)]
_Notes = Annotated[str, Field(max_length=500)]
_Name = Annotated[str, Field(min_length=1, max_length=120)]
_Day = Annotated[int, Field(ge=1, le=31)]
_IfMatch = Annotated[str | None, Header(alias="If-Match")]
_Key = Annotated[str | None, Header(alias="Idempotency-Key")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MadeAllocation(_Model):
    type: Literal["goal", "loan"]
    name: str
    amount_eur: float


class IncomeEntry(_Model):
    id: str
    date: Date | None
    source: str
    income_type: str
    hours: float | None
    rate: float | None
    budgeted: float
    actual: float
    currency: str
    budgeted_eur: float
    actual_eur: float
    notes: str
    read_only: bool
    revision: str
    # Active automatic deposits and loan payments made from this income.
    # Always empty in the deleted list.
    allocations: list[MadeAllocation] = Field(default_factory=list)


class IncomeResponse(_Model):
    start: Date
    end_exclusive: Date
    entries: list[IncomeEntry]
    total_eur: float
    deleted: list[IncomeEntry]
    unallocated_eur: float


class Salary(_Model):
    amount: float
    currency: str
    day: int
    active: bool
    revision: str


class Raise(_Model):
    id: str
    amount: float
    currency: str
    amount_eur: float
    effective_date: Date | None
    note: str


class IncomeCard(_Model):
    id: str
    description: str
    income_type: str
    amount: float
    currency: str
    due_day: int | None
    logged_this_month: bool
    from_salary: bool
    revision: str


class AllocationTarget(_Model):
    type: Literal["goal", "loan"]
    ref: str = Field(min_length=1, max_length=500)
    pct: float = Field(gt=0, le=100, allow_inf_nan=False)


class StoredTarget(_Model):
    """A target as stored, so that a bad legacy rule can still be shown."""
    type: str
    ref: str
    pct: float


class AllocationRules(_Model):
    enabled: bool
    targets: list[StoredTarget]
    revision: str


class LoanOption(_Model):
    id: str
    name: str


class IncomeSetupResponse(_Model):
    salary: Salary
    raises: list[Raise]
    cards: list[IncomeCard]
    allocation: AllocationRules
    goals: list[str]
    loans: list[LoanOption]


class IncomeCreate(_Model):
    income_type: _Type = "Other"
    amount: _Money | None = None
    currency: _Currency = "EUR"
    date: Date | None = None
    hours: float | None = Field(default=None, gt=0, le=744)
    rate: _Money | None = None
    budgeted: _Money | None = None
    notes: _Notes = ""
    use_fixed_salary: bool = False
    record_raise: bool = False
    card_id: str | None = Field(default=None, max_length=64)


class IncomePatch(_Model):
    date: Date | None = None
    income_type: _Type | None = None
    actual: _Money | None = None
    budgeted: _Money | None = None
    currency: _Currency | None = None
    notes: _Notes | None = None


class SalaryUpdate(_Model):
    amount: _Money
    currency: _Currency
    day: _Day
    active: bool


class RaiseCreate(_Model):
    amount: _Money
    currency: _Currency
    effective_date: Date
    note: _Notes = ""


class CardInput(_Model):
    description: _Name
    income_type: _Type = "Other"
    amount: _Money
    currency: _Currency = "EUR"
    due_day: _Day | None = None


class AllocationUpdate(_Model):
    enabled: bool
    targets: list[AllocationTarget] = Field(max_length=income_commands.MAX_TARGETS)


class AllocationResult(_Model):
    type: str
    ref: str
    pct: float
    amount_eur: float
    detail: str | None = None
    error: str | None = None


class AllocationSummary(_Model):
    enabled: bool
    scaled: bool
    applied: list[AllocationResult]
    skipped: list[AllocationResult]
    errors: list[AllocationResult]


class IncomeMutationResponse(_Model):
    changed: bool
    revision: int | None = None
    affected_ids: list[str] = Field(default_factory=list, max_length=10)
    message: str | None = None
    allocation: AllocationSummary | None = None


def register_income_routes(api, current_user: Callable[..., dict[str, Any]],
                           require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1/income", tags=["income"])

    def run(command, user: dict[str, Any], *args, **kwargs
            ) -> IncomeMutationResponse:
        try:
            outcome = command(int(user["user_id"]), *args, **kwargs)
        except income_commands.IncomeCommandError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        return IncomeMutationResponse(
            changed=outcome.changed, revision=outcome.revision,
            affected_ids=list(outcome.affected_ids), message=outcome.message,
            allocation=outcome.allocation)

    @router.get("", response_model=IncomeResponse, responses=_READ_ERRORS)
    def income(period: str = Query("current", max_length=20),
               user: dict[str, Any] = Depends(current_user)) -> IncomeResponse:
        _period(period)  # 422 PERIOD_INVALID for a bad month
        return IncomeResponse(**income_commands.list_entries(
            int(user["user_id"]), period))

    @router.get("/setup", response_model=IncomeSetupResponse,
                responses=_READ_ERRORS)
    def setup(user: dict[str, Any] = Depends(current_user)
              ) -> IncomeSetupResponse:
        return IncomeSetupResponse(**income_commands.setup_view(
            int(user["user_id"])))

    @router.post("/entries", response_model=IncomeMutationResponse,
                 responses=_CREATE_ERRORS)
    def log_income(body: IncomeCreate, idempotency_key: _Key = None,
                   user: dict[str, Any] = Depends(require_csrf)
                   ) -> IncomeMutationResponse:
        return run(income_commands.log_income, user, **body.model_dump(),
                   idempotency_key=idempotency_key)

    @router.patch("/entries/{income_id}", response_model=IncomeMutationResponse,
                  responses=_EDIT_ERRORS)
    def update_income(income_id: str, body: IncomePatch,
                      if_match: _IfMatch = None, idempotency_key: _Key = None,
                      user: dict[str, Any] = Depends(require_csrf)
                      ) -> IncomeMutationResponse:
        return run(income_commands.update_income, user, income_id,
                   body.model_dump(exclude_none=True), if_match=if_match,
                   idempotency_key=idempotency_key)

    @router.delete("/entries/{income_id}", response_model=IncomeMutationResponse,
                   responses=_EDIT_ERRORS)
    def delete_income(income_id: str, undo_allocations: bool = False,
                      if_match: _IfMatch = None,
                      idempotency_key: _Key = None,
                      user: dict[str, Any] = Depends(require_csrf)
                      ) -> IncomeMutationResponse:
        return run(income_commands.delete_income, user, income_id,
                   undo_allocations=undo_allocations, if_match=if_match, idempotency_key=idempotency_key)

    @router.post("/entries/{income_id}/restore",
                 response_model=IncomeMutationResponse, responses=_EDIT_ERRORS)
    def restore_income(income_id: str, if_match: _IfMatch = None,
                       idempotency_key: _Key = None,
                       user: dict[str, Any] = Depends(require_csrf)
                       ) -> IncomeMutationResponse:
        return run(income_commands.restore_income, user, income_id,
                   if_match=if_match, idempotency_key=idempotency_key)

    @router.patch("/salary", response_model=IncomeMutationResponse,
                  responses=_EDIT_ERRORS)
    def save_salary(body: SalaryUpdate, if_match: _IfMatch = None,
                    idempotency_key: _Key = None,
                    user: dict[str, Any] = Depends(require_csrf)
                    ) -> IncomeMutationResponse:
        return run(income_commands.save_salary, user, **body.model_dump(),
                   if_match=if_match, idempotency_key=idempotency_key)

    @router.post("/raises", response_model=IncomeMutationResponse,
                 responses=_EDIT_ERRORS)
    def record_raise(body: RaiseCreate, if_match: _IfMatch = None,
                     idempotency_key: _Key = None,
                     user: dict[str, Any] = Depends(require_csrf)
                     ) -> IncomeMutationResponse:
        return run(income_commands.record_raise, user, **body.model_dump(),
                   if_match=if_match, idempotency_key=idempotency_key)

    @router.post("/cards", response_model=IncomeMutationResponse,
                 responses=_CREATE_ERRORS)
    def add_card(body: CardInput, idempotency_key: _Key = None,
                 user: dict[str, Any] = Depends(require_csrf)
                 ) -> IncomeMutationResponse:
        return run(income_commands.save_card, user, **body.model_dump(),
                   idempotency_key=idempotency_key)

    @router.patch("/cards/{card_id}", response_model=IncomeMutationResponse,
                  responses=_EDIT_ERRORS)
    def update_card(card_id: str, body: CardInput, if_match: _IfMatch = None,
                    idempotency_key: _Key = None,
                    user: dict[str, Any] = Depends(require_csrf)
                    ) -> IncomeMutationResponse:
        return run(income_commands.save_card, user, card_id, **body.model_dump(),
                   if_match=if_match, idempotency_key=idempotency_key)

    @router.delete("/cards/{card_id}", response_model=IncomeMutationResponse,
                   responses=_EDIT_ERRORS)
    def delete_card(card_id: str, if_match: _IfMatch = None,
                    idempotency_key: _Key = None,
                    user: dict[str, Any] = Depends(require_csrf)
                    ) -> IncomeMutationResponse:
        return run(income_commands.delete_card, user, card_id,
                   if_match=if_match, idempotency_key=idempotency_key)

    @router.patch("/allocation", response_model=IncomeMutationResponse,
                  responses=_EDIT_ERRORS)
    def save_allocation(body: AllocationUpdate, if_match: _IfMatch = None,
                        idempotency_key: _Key = None,
                        user: dict[str, Any] = Depends(require_csrf)
                        ) -> IncomeMutationResponse:
        return run(income_commands.save_allocation, user, **body.model_dump(),
                   if_match=if_match, idempotency_key=idempotency_key)

    api.include_router(router)
