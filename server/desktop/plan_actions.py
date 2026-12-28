"""Plan actions for the desktop client (NJO-13): recurring templates.

Thin handlers: the services own the transaction, the idempotency lifecycle
and every check. Each item has a ``revision``; a change to it must send that
value as If-Match (428 without it, 409 PLAN_REVISION_CONFLICT when stale).
A create has no earlier version, so it takes only the Idempotency-Key.
"""

from __future__ import annotations

from datetime import date as _iso_date
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_payload, error_responses
from services import recurring_commands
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
    state: str  # due | overdue | logged | upcoming | inactive
    sort_order: int
    revision: str


class RecurringResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[RecurringTemplate]
    order_revision: str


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

    api.include_router(router)
