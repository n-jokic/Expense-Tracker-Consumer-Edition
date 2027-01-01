"""Plan actions for the desktop client (NJO-13): recurring templates, loans
and planned purchases.

Thin handlers: the services own the transaction, the idempotency lifecycle
and every check. Each item has a ``revision``; a change to it must send that
value as If-Match (428 without it, 409 PLAN_REVISION_CONFLICT when stale).
A create has no earlier version, so it takes only the Idempotency-Key.
"""

from __future__ import annotations

from datetime import date as _iso_date
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_payload, error_responses
from domain.money import MAX_SAVINGS_TARGET
from services import (loan_commands, plan_layout, planned_purchases,
                      recurring_commands)
from services.plan_commands import PlanCommandError, PlanOutcome
from .activity_mutations import MutationResponse

_READ_ERRORS = error_responses(401, 404, 405, 422, 500)
_WRITE_ERRORS = error_responses(400, 401, 403, 404, 405, 409, 422, 428, 500)
_CREATE_ERRORS = error_responses(400, 401, 403, 404, 405, 409, 422, 500)

_IF_MATCH = Header(default=None, alias="If-Match")
_KEY = Header(default=None, alias="Idempotency-Key")


class RecurringInput(BaseModel):
    """All editable fields of a template. An edit replaces every field."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    subcategory: str = Field(default="", max_length=80)
    amount: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    due_day: int | None = Field(default=None, ge=1, le=31)
    start_month: str | None = Field(
        default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    notes: str = Field(default="", max_length=500)
    active: bool = True


class RecurringLogInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount: float = Field(gt=0)
    date: _iso_date


class RecurringOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(max_length=80)
    ids: list[str] = Field(min_length=1, max_length=500)


# Read models have no length limits: a long legacy or synced value must not
# fail the whole list.
class RecurringTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    description: str
    category: str
    subcategory: str
    amount: float
    currency: str
    amount_eur: float
    due_day: int | None
    due_date: _iso_date | None
    start_month: str | None
    notes: str
    active: bool
    state: str  # due | overdue | logged | average | upcoming | inactive
    sort_order: int
    revision: str


class RecurringResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[RecurringTemplate]
    order_revision: str
    collapsed_groups: list[str]
    layout_revision: str


class LayoutInput(BaseModel):
    """The category groups on screen, in order, and which are collapsed."""

    model_config = ConfigDict(extra="forbid")

    group_order: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        max_length=500)
    collapsed_groups: list[Annotated[str, Field(min_length=1, max_length=80)]] = (
        Field(max_length=500))


class LoanInput(BaseModel):
    """All editable terms of a loan. An edit replaces every field."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=120)
    principal: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    annual_rate: float = Field(ge=0, le=100)
    start_date: _iso_date
    term_months: int = Field(ge=1, le=600)
    payment_day: int = Field(ge=1, le=31)
    early_repayment_surcharge_type: Literal["fixed", "percent"] = "fixed"
    early_repayment_surcharge_value: float = Field(default=0.0, ge=0)
    notes: str = Field(default="", max_length=500)


class LoanPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount: float = Field(gt=0)
    date: _iso_date


class LoanEarlyRepaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    principal: float = Field(gt=0)
    fee_type: Literal["fixed", "percent"]
    fee_value: float = Field(ge=0)
    date: _iso_date
    save_fee_as_default: bool = False


class LoanPaymentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    date: _iso_date
    amount_eur: float
    surcharge_eur: float
    type: str


class LoanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    principal: float
    currency: str
    principal_eur: float
    annual_rate: float
    start_date: _iso_date | None
    term_months: int
    payment_day: int
    status: str
    notes: str
    early_repayment_surcharge_type: str
    early_repayment_surcharge_value: float
    monthly_payment_eur: float
    remaining_eur: float
    remaining: float | None
    payoff_amount: float | None
    expected_payment: float | None
    remaining_months: int
    payoff_date: _iso_date | None
    interest_paid_eur: float
    next_interest_eur: float
    next_principal_eur: float
    total_cost_eur: float
    repaid_ratio: float
    overdue: bool
    payments: list[LoanPaymentItem]
    revision: str


class LoansResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[LoanItem]


class PurchaseInput(BaseModel):
    """All editable fields of a planned purchase. An edit replaces every
    field. ``status`` must stay "bought" for a bought item, because only buy
    and refund change that. ``funding_goal_ref`` is a ``ref`` of the listed
    goals; "new_goal" creates the savings goal in the same transaction."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=80)
    price: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    usage_hours: float = Field(default=0.0, ge=0, le=744)
    importance: int = Field(default=3, ge=1, le=5)
    status: Literal["wishlist", "saving", "bought"] = "wishlist"
    notes: str = Field(default="", max_length=500)
    funding_source: Literal["unallocated", "savings_goal", "new_goal"] | None = None
    funding_goal_ref: str | None = Field(default=None, max_length=64)
    new_goal_name: str = Field(default="", max_length=80)
    new_goal_target_eur: float = Field(default=0.0, ge=0, le=MAX_SAVINGS_TARGET)


class PurchaseOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(max_length=80)
    ids: list[str] = Field(min_length=1, max_length=500)


class PurchaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    category: str
    price: float
    currency: str
    price_eur: float
    buy_price_eur: float | None
    usage_hours: float
    importance: int
    status: str
    notes: str
    funding_source: str | None
    funding_goal_ref: str | None
    funding_summary: str
    work_hours: float | None
    quadrant: str | None
    revision: str


class PurchaseGoal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str
    name: str


class PurchasesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PurchaseItem]
    goals: list[PurchaseGoal]
    hourly_rate_eur: float
    hourly_rate_source: str  # income | salary | none
    median_work_hours: float
    median_usage_hours: float
    order_revision: str
    collapsed_groups: list[str]
    layout_revision: str


def _response(outcome: PlanOutcome) -> MutationResponse:
    return MutationResponse(changed=outcome.changed, revision=outcome.revision,
                            affected_ids=list(outcome.affected_ids)[:10],
                            message=outcome.message)


def register_plan_action_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/plan", tags=["plan"])

    @api.exception_handler(PlanCommandError)
    async def plan_command_error(request: Request, exc: PlanCommandError):
        return JSONResponse(status_code=exc.status,
                            content=error_payload(**exc.detail))

    @router.get("/recurring", response_model=RecurringResponse,
                responses=_READ_ERRORS)
    def recurring(user: dict[str, Any] = Depends(current_user)):
        return recurring_commands.list_recurring(int(user["user_id"]))

    @router.post("/recurring", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def create_recurring(body: RecurringInput,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(recurring_commands.save_template(
            int(user["user_id"]), body.model_dump(),
            idempotency_key=idempotency_key))

    @router.post("/recurring/reorder", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def reorder_recurring(body: RecurringOrderInput,
                          if_match: str | None = _IF_MATCH,
                          idempotency_key: str | None = _KEY,
                          user: dict[str, Any] = Depends(require_csrf)):
        return _response(recurring_commands.reorder_templates(
            int(user["user_id"]), category=body.category, ids=body.ids,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.patch("/recurring/{template_id}", response_model=MutationResponse,
                  responses=_WRITE_ERRORS)
    def edit_recurring(template_id: str, body: RecurringInput,
                       if_match: str | None = _IF_MATCH,
                       idempotency_key: str | None = _KEY,
                       user: dict[str, Any] = Depends(require_csrf)):
        return _response(recurring_commands.save_template(
            int(user["user_id"]), body.model_dump(), template_id=template_id,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.delete("/recurring/{template_id}", response_model=MutationResponse,
                   responses=_WRITE_ERRORS)
    def remove_recurring(template_id: str,
                         if_match: str | None = _IF_MATCH,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(recurring_commands.remove_template(
            int(user["user_id"]), template_id, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/recurring/{template_id}/log", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def log_recurring(template_id: str, body: RecurringLogInput,
                      if_match: str | None = _IF_MATCH,
                      idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(recurring_commands.log_template(
            int(user["user_id"]), template_id, amount=body.amount,
            entry_date=body.date, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/layout/{area}", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_layout(area: Literal["recurring", "big_purchases"],
                    body: LayoutInput,
                    if_match: str | None = _IF_MATCH,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(plan_layout.save_layout(
            int(user["user_id"]), area, **body.model_dump(),
            if_match=if_match, idempotency_key=idempotency_key))

    @router.get("/loans", response_model=LoansResponse, responses=_READ_ERRORS)
    def loans(user: dict[str, Any] = Depends(current_user)):
        return {"items": loan_commands.list_loans(int(user["user_id"]))}

    @router.post("/loans", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def create_loan(body: LoanInput,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.save_loan(
            int(user["user_id"]), body.model_dump(),
            idempotency_key=idempotency_key))

    @router.patch("/loans/{loan_id}", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def edit_loan(loan_id: str,
                  body: LoanInput,
                  if_match: str | None = _IF_MATCH,
                  idempotency_key: str | None = _KEY,
                  user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.save_loan(
            int(user["user_id"]), body.model_dump(), loan_id=loan_id,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.delete("/loans/{loan_id}", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def delete_loan(loan_id: str,
                    if_match: str | None = _IF_MATCH,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.delete_loan(
            int(user["user_id"]), loan_id,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/loans/{loan_id}/payments", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def pay_loan(loan_id: str,
                 body: LoanPaymentInput,
                 if_match: str | None = _IF_MATCH,
                 idempotency_key: str | None = _KEY,
                 user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.pay_loan(
            int(user["user_id"]), loan_id, amount=body.amount,
            entry_date=body.date,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/loans/{loan_id}/early-repayment", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def repay_loan_early(loan_id: str,
                         body: LoanEarlyRepaymentInput,
                         if_match: str | None = _IF_MATCH,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.pay_loan(
            int(user["user_id"]), loan_id, amount=body.principal,
            entry_date=body.date, fee_type=body.fee_type,
            fee_value=body.fee_value, save_fee=body.save_fee_as_default,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/loans/{loan_id}/archive", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def archive_loan(loan_id: str,
                     if_match: str | None = _IF_MATCH,
                     idempotency_key: str | None = _KEY,
                     user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.set_archived(
            int(user["user_id"]), loan_id, archived=True,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/loans/{loan_id}/reopen", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def reopen_loan(loan_id: str,
                    if_match: str | None = _IF_MATCH,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(loan_commands.set_archived(
            int(user["user_id"]), loan_id, archived=False,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.get("/purchases", response_model=PurchasesResponse,
                responses=_READ_ERRORS)
    def purchases(user: dict[str, Any] = Depends(current_user)):
        return planned_purchases.list_purchases(int(user["user_id"]))

    @router.post("/purchases", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def create_purchase(body: PurchaseInput,
                        idempotency_key: str | None = _KEY,
                        user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.save_purchase(
            int(user["user_id"]), body.model_dump(),
            idempotency_key=idempotency_key))

    @router.post("/purchases/reorder", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def reorder_purchases(body: PurchaseOrderInput,
                          if_match: str | None = _IF_MATCH,
                          idempotency_key: str | None = _KEY,
                          user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.reorder_purchases(
            int(user["user_id"]), category=body.category, ids=body.ids,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.patch("/purchases/{purchase_id}", response_model=MutationResponse,
                  responses=_WRITE_ERRORS)
    def edit_purchase(purchase_id: str,
                      body: PurchaseInput,
                      if_match: str | None = _IF_MATCH,
                      idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.save_purchase(
            int(user["user_id"]), body.model_dump(), purchase_id=purchase_id,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.delete("/purchases/{purchase_id}", response_model=MutationResponse,
                   responses=_WRITE_ERRORS)
    def delete_purchase(purchase_id: str,
                        if_match: str | None = _IF_MATCH,
                        idempotency_key: str | None = _KEY,
                        user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.delete_purchase(
            int(user["user_id"]), purchase_id, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/purchases/{purchase_id}/buy", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def buy_purchase(purchase_id: str,
                     if_match: str | None = _IF_MATCH,
                     idempotency_key: str | None = _KEY,
                     user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.buy_purchase(
            int(user["user_id"]), purchase_id, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/purchases/{purchase_id}/refund", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def refund_purchase(purchase_id: str,
                        if_match: str | None = _IF_MATCH,
                        idempotency_key: str | None = _KEY,
                        user: dict[str, Any] = Depends(require_csrf)):
        return _response(planned_purchases.refund_purchase(
            int(user["user_id"]), purchase_id, if_match=if_match,
            idempotency_key=idempotency_key))

    api.include_router(router)
