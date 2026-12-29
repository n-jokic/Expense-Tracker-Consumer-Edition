"""Home page extras for the native desktop client (NJO-14): the numbers of the
legacy dashboard, household view, one-tap logging and saved charts."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from services import commands, home_commands, home_queries
from .activity_mutations import MutationResponse, _reject_command
from .activity_mutations import _response as _expense_response
from .home_activity import CategoryTotal, PeriodResponse, TopExpense, chart_period
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _READ_ERRORS,
                           _WRITE_ERRORS, _response)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Bill(_Model):
    id: str
    due: Date
    name: str
    amount_eur: float


class Allocation(_Model):
    unallocated_eur: float
    received_eur: float
    spent_eur: float
    allocated_eur: float


class MonthPlan(_Model):
    budgets_eur: float
    spent_eur: float
    reserve_eur: float
    unpaid_bills: int


class FunMoneyMonth(_Model):
    spent_eur: float
    allowance_eur: float
    bonus_eur: float


class PanelRow(_Model):
    label: str
    amount_eur: float


class Panel(_Model):
    id: str
    title: str
    visualization: Literal["line", "bar", "pie"]
    rows: list[PanelRow]


class Preset(_Model):
    # No limits: the legacy page can store values that the input refuses.
    id: str
    label: str
    amount: float
    currency: str
    category: str
    subcategory: str
    description: str


class PresetInput(_Model):
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=60)
    amount: float = Field(ge=0, le=1_000_000)
    currency: str = Field(max_length=12)
    category: str = Field(max_length=80)
    subcategory: str = Field(default="", max_length=80)
    description: str = Field(min_length=1, max_length=240)


class OverviewResponse(_Model):
    period: PeriodResponse
    income_eur: float
    previous_income_eur: float
    expenses_eur: float
    previous_expenses_eur: float
    saved_eur: float
    after_funding_eur: float
    savings_rate_pct: float
    fixed_costs_eur: float
    bill_count: int
    debt_eur: float
    debt_free_date: Date | None
    net_worth_eur: float
    upcoming_bills: list[Bill]
    allocation: Allocation
    month_plan: MonthPlan
    fun_money: FunMoneyMonth
    panels: list[Panel]
    panels_revision: str
    in_household: bool
    intelligence: str


class HouseholdOverviewResponse(_Model):
    period: PeriodResponse
    spending_eur: float
    member_count: int
    category_totals: list[CategoryTotal]
    top_expenses: list[TopExpense]


class PresetsResponse(_Model):
    presets: list[Preset]
    revision: str
    categories: dict[str, list[str]]
    currencies: list[str]


class PresetsInput(_Model):
    presets: list[PresetInput] = Field(max_length=30)


class PresetLogInput(_Model):
    amount: float | None = Field(default=None, gt=0, le=1_000_000)


class PanelInput(_Model):
    title: str = Field(max_length=120)
    recipe: str = Field(max_length=40)
    visualization: str = Field(max_length=10)
    limit: int


class LayoutResponse(_Model):
    folded: list[str]
    revision: str


class FoldInput(_Model):
    part: str = Field(max_length=80)
    folded: bool


class PanelMoveInput(_Model):
    direction: Literal["up", "down"]


_PERIOD = Annotated[str, Query(max_length=30)]


def register_home_overview_routes(api, current_user: Callable[..., dict[str, Any]],
                                  require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1/home", tags=["home"])

    @router.get("/overview", response_model=OverviewResponse, responses=_READ_ERRORS)
    def overview(period: _PERIOD = "current",
                 user: dict[str, Any] = Depends(current_user)):
        uid = int(user["user_id"])
        return {**home_queries.overview(uid, chart_period(period)),
                "panels_revision": home_commands.panels_revision(db.get_settings(uid))}

    @router.get("/household", response_model=HouseholdOverviewResponse,
                responses=_READ_ERRORS)
    def household(period: _PERIOD = "current",
                  user: dict[str, Any] = Depends(current_user)):
        view = home_queries.household_overview(int(user["user_id"]), chart_period(period))
        if view is None:
            raise HTTPException(404, detail={"code": "HOUSEHOLD_NOT_FOUND",
                                             "message": "You are not in a household."})
        return view

    @router.get("/presets", response_model=PresetsResponse, responses=_READ_ERRORS)
    def presets(user: dict[str, Any] = Depends(current_user)):
        from domain.money import SUPPORTED_CURRENCIES
        uid = int(user["user_id"])
        items = home_queries.load_presets(uid)
        return {"presets": items, "revision": home_commands.presets_revision(items),
                "categories": db.effective_taxonomy(uid)[1],
                "currencies": list(SUPPORTED_CURRENCIES)}

    @router.post("/presets", response_model=MutationResponse, responses=_WRITE_ERRORS)
    def save_presets(body: PresetsInput, if_match: str | None = _IF_MATCH,
                     idempotency_key: str | None = _KEY,
                     user: dict[str, Any] = Depends(require_csrf)):
        return _response(home_commands.save_presets(
            int(user["user_id"]), [p.model_dump() for p in body.presets],
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/presets/{preset_id}/log", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def log_preset(preset_id: str, body: PresetLogInput,
                   idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        uid = int(user["user_id"])
        preset = next((p for p in home_queries.load_presets(uid)
                       if p["id"] == preset_id), None)
        if preset is None:
            raise HTTPException(404, detail={"code": "PRESET_NOT_FOUND",
                                             "message": "This button does not exist any more."})
        amount = body.amount or preset["amount"]
        try:
            result = commands.add_expense(
                uid, description=preset["description"], amount=amount,
                amount_eur=commands._expense_to_eur(uid, amount, preset["currency"]),
                currency=preset["currency"], category=preset["category"],
                subcategory=preset["subcategory"], notes="Quick-add",
                via="desktop", idempotency_key=idempotency_key)
        except commands.CommandError as exc:
            raise _reject_command(exc) from exc
        return _expense_response(result, f"{preset['label']} logged.")

    @router.get("/layout", response_model=LayoutResponse, responses=_READ_ERRORS)
    def layout(user: dict[str, Any] = Depends(current_user)):
        settings = db.get_settings(int(user["user_id"])) or {}
        return {"folded": home_commands.folded_parts(settings),
                "revision": home_commands.folded_revision(settings)}

    @router.post("/layout", response_model=MutationResponse, responses=_WRITE_ERRORS)
    def fold(body: FoldInput, if_match: str | None = _IF_MATCH,
             idempotency_key: str | None = _KEY,
             user: dict[str, Any] = Depends(require_csrf)):
        return _response(home_commands.fold(
            int(user["user_id"]), body.part, body.folded, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/panels", response_model=MutationResponse, responses=_CREATE_ERRORS)
    def add_panel(body: PanelInput, idempotency_key: str | None = _KEY,
                  user: dict[str, Any] = Depends(require_csrf)):
        return _response(home_commands.add_panel(
            int(user["user_id"]), body.model_dump(), idempotency_key=idempotency_key))

    @router.post("/panels/{panel_id}/move", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def move_panel(panel_id: str, body: PanelMoveInput,
                   if_match: str | None = _IF_MATCH,
                   idempotency_key: str | None = _KEY,
                   user: dict[str, Any] = Depends(require_csrf)):
        return _response(home_commands.change_panel(
            int(user["user_id"]), panel_id, body.direction, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.delete("/panels/{panel_id}", response_model=MutationResponse,
                   responses=_WRITE_ERRORS)
    def delete_panel(panel_id: str, if_match: str | None = _IF_MATCH,
                     idempotency_key: str | None = _KEY,
                     user: dict[str, Any] = Depends(require_csrf)):
        return _response(home_commands.change_panel(
            int(user["user_id"]), panel_id, "remove", if_match=if_match,
            idempotency_key=idempotency_key))

    api.include_router(router)
