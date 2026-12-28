"""Savings edits for the desktop Plan page (NJO-14): goals, entries and terms.

Thin handlers, like plan_actions.py, which also registers the error handler
for ``PlanCommandError``. A goal name never travels in the URL path."""

from __future__ import annotations

from datetime import date as _iso_date
from typing import Any, Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from domain.money import MAX_SAVINGS_TARGET
from services import savings_edit_commands as edits
from .activity_mutations import MutationResponse
from .plan_actions import (_IF_MATCH, _KEY, _READ_ERRORS, _WRITE_ERRORS,
                           _response)


class GoalEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = Field(min_length=1, max_length=120)
    target_eur: float = Field(ge=0, le=MAX_SAVINGS_TARGET)
    interest_rate: float = Field(ge=0, le=100)


class EntryEditInput(BaseModel):
    """All editable fields of an entry. An edit replaces every field."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    date: _iso_date
    amount: float
    currency: str = Field(min_length=1, max_length=12)
    target_eur: float = Field(ge=0, le=MAX_SAVINGS_TARGET)
    interest_rate: float = Field(ge=0, le=100)
    notes: str = Field(default="", max_length=500)


class TermEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    amount: float = Field(gt=0)
    currency: str = Field(min_length=1, max_length=12)
    annual_rate: float = Field(ge=0, le=100)
    start_date: _iso_date
    maturity_date: _iso_date


# Read models have no length limits: a long legacy or synced value must not
# fail the whole list.
class SavingsEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    date: _iso_date | None
    goal_name: str
    amount: float
    currency: str
    amount_eur: float
    target_eur: float
    interest_rate: float
    notes: str
    balance_eur: float
    owner: str | None
    revision: str


class TrashedTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    goal_name: str
    amount_eur: float
    revision: str


class GoalProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_name: str
    interest_eur: float
    average_entry_eur: float
    target_eur: float
    months_to_goal: int | None
    projected_date: _iso_date | None


class SavingsRecordsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[SavingsEntry]
    trash: list[SavingsEntry]
    term_trash: list[TrashedTerm]
    goals: list[GoalProgress]
    saved_this_year_eur: float
    interest_eur: float


def register_savings_edit_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/plan/savings", tags=["plan"])

    @router.get("/entries", response_model=SavingsRecordsResponse,
                responses=_READ_ERRORS)
    def savings_records(user: dict[str, Any] = Depends(current_user)):
        return edits.list_records(int(user["user_id"]))

    @router.patch("/goals", response_model=MutationResponse,
                  responses=_WRITE_ERRORS)
    def edit_goal(body: GoalEditInput,
                  if_match: str | None = _IF_MATCH,
                  idempotency_key: str | None = _KEY,
                  user: dict[str, Any] = Depends(require_csrf)):
        return _response(edits.edit_goal(
            int(user["user_id"]), **body.model_dump(), if_match=if_match,
            idempotency_key=idempotency_key))

    @router.patch("/entries/{entry_id}", response_model=MutationResponse,
                  responses=_WRITE_ERRORS)
    def edit_entry(entry_id: str, body: EntryEditInput,
                   confirmed: bool = False,
                   if_match: str | None = _IF_MATCH,
                   idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(edits.edit_entry(
            int(user["user_id"]), entry_id, body.model_dump(),
            confirmed=confirmed, if_match=if_match, idempotency_key=idempotency_key))

    @router.delete("/entries/{entry_id}", response_model=MutationResponse,
                   responses=_WRITE_ERRORS)
    def trash_entry(entry_id: str, confirmed: bool = False,
                    if_match: str | None = _IF_MATCH,
                    idempotency_key: str | None = _KEY,
                    user: dict[str, Any] = Depends(require_csrf)):
        return _response(edits.trash_entry(
            int(user["user_id"]), entry_id, confirmed=confirmed,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.patch("/terms/{account_id}", response_model=MutationResponse,
                  responses=_WRITE_ERRORS)
    def edit_term(account_id: str, body: TermEditInput,
                  if_match: str | None = _IF_MATCH,
                  idempotency_key: str | None = _KEY,
                  user: dict[str, Any] = Depends(require_csrf)):
        return _response(edits.edit_term(
            int(user["user_id"]), account_id, body.model_dump(),
            if_match=if_match, idempotency_key=idempotency_key))

    api.include_router(router)
