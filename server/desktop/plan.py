"""Plan surface for the native desktop client: the read-only Plan summary
plus Wave 5C-1 bounded budget entry (list / upsert / delete per-category
budget rows and the overall monthly budget setting), Wave 5D-1 savings
core money flows (goal list, create-by-first-deposit, rename, archive,
deposit, withdraw, row restore) and Wave 5E-1 savings terms & interest
(term list, open, settle, archive, restore, monthly interest posting).

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key, need the
revision of the data they change (If-Match, except for new entries) and
delegate to services/budget_commands.py / services/savings_commands.py,
which own the ENTIRE durable idempotency lifecycle (claim-first, replay,
release-on-failure) — this module holds no sessions and no ORM references,
mirroring server/desktop/activity_receipts.py conventions.
"""

from __future__ import annotations

from datetime import date
from datetime import date as _iso_date  # unshadowed for `date: ...` fields
import math
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from domain.errors import error_responses as _error_responses
from services import budget_commands
from services import finance_queries as finance
from services import savings_commands
from services.plan_commands import PlanCommandError
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse, RowId
from .home_activity import PeriodResponse, _period

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
_MUTATION_ERROR_RESPONSES = _error_responses(
    401, 403, 404, 405, 409, 422, 428, 500)
# Savings mutations add 400 (IDEMPOTENCY_KEY_INVALID) to the mutation set.
_SAVINGS_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 428, 500)

_IF_MATCH = Header(default=None, alias="If-Match")

# Transport bound only (mirrors the receipt item cap): rows are one per
# (user, year, month, category, subcategory), so 500 is generous; capping
# keeps the response contract safe no matter how large a taxonomy grows.
_MAX_BUDGET_ROWS = 500


class BudgetItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(max_length=80)
    budgeted_eur: float
    actual_eur: float
    remaining_eur: float
    utilization: float


class SavingsGoal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_name: str = Field(max_length=120)
    balance_eur: float
    target_eur: float
    progress: float
    interest_rate_pct: float


class SavingsGoalItem(BaseModel):
    """One goal in the dedicated savings list (the /plan summary's
    SavingsGoal plus the goal's native display currency — the LAST row's
    currency, per services/savings_commands.list_goals)."""

    model_config = ConfigDict(extra="forbid")

    goal_name: str = Field(max_length=120)
    balance_eur: float
    target_eur: float
    progress: float
    interest_rate_pct: float
    currency: str = Field(max_length=12)
    revision: str


class SavingsGoalsResponse(BaseModel):
    """GET /plan/savings/goals — goals (sorted by name), totals and the
    canonical unallocated pool."""

    model_config = ConfigDict(extra="forbid")

    goals: list[SavingsGoalItem] = Field(max_length=100)
    total_balance_eur: float
    interest_total_eur: float
    unallocated_eur: float


class TermItem(BaseModel):
    """One term deposit in GET /plan/savings/terms — the legacy term card's
    value math (accrued/maturity values, days left, matured flag) over the
    ordered db.get_savings_accounts frame."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    goal_name: str = Field(max_length=120)
    name: str = Field(max_length=120)
    amount: float
    amount_eur: float
    currency: str = Field(max_length=12)
    annual_rate: float
    early_annual_rate: float | None = None
    current_value_eur: float
    maturity_value_eur: float
    days_left: int | None = None
    matured: bool
    status: str = Field(max_length=24)
    start_date: date | None = None
    maturity_date: date | None = None
    revision: str


class TermsResponse(BaseModel):
    """GET /plan/savings/terms — terms plus the Locked (term) KPI
    (finance_queries.get_locked_savings parity)."""

    model_config = ConfigDict(extra="forbid")

    terms: list[TermItem] = Field(max_length=100)
    locked_eur: float
    count: int = Field(ge=0)


class RecurringItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(max_length=200)
    category: str = Field(max_length=80)
    amount_eur: float


class BigPurchaseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=200)
    category: str = Field(max_length=80)
    price_eur: float
    status: str = Field(max_length=24)
    importance: str = Field(max_length=24)
    funding_source: str = Field(max_length=32)


class DebtSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_debt_eur: float
    monthly_payments_eur: float
    debt_free_date: date | None = None
    active_loan_count: int = Field(ge=0)


class BudgetUpsertRequest(BaseModel):
    """One monthly budget row (subcategory "" = entire category, the
    legacy "(entire category)" picker in app_pages/budgets.py:140-141).
    Period range (2000-2100 / 1-12) and the EUR ceiling are SERVICE-level
    rejections (MUTATION_REJECTED), so year/month carry no pydantic
    bounds here."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    year: int
    month: int
    category: str = Field(min_length=1, max_length=80)
    subcategory: str = Field(default="", max_length=80)
    amount: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)


class OverallBudgetRequest(BaseModel):
    """amount 0 = "no overall budget" — the legacy page's ONLY clear
    mechanism (app_pages/budgets.py:82-95 number_input min_value=0.0; a
    saved 0 stores monthly_budget=0.0). The service skips FX and the cap
    for 0 and IGNORES currency on the clear (nothing to convert); positive
    amounts convert to EUR and are capped to (0, 10_000_000] EUR there."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount: float = Field(ge=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)


class BudgetRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    year: int
    month: int
    category: str
    subcategory: str
    budgeted_eur: float
    spent_eur: float
    revision: str


class BudgetRowsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[BudgetRow] = Field(max_length=_MAX_BUDGET_ROWS)
    # The overall monthly budget (0 = none) and all spending of this month.
    overall_budget_eur: float
    overall_budget_revision: str
    month_spent_eur: float


class BudgetSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    amount_eur: float


# ── Wave 5D-1: savings request bodies ────────────────────────────────────────
# Amount bounds beyond > 0 / finite are SERVICE-level (the (0, 1M] EUR cap
# applies AFTER user-rate conversion, and currency codes are validated
# against SUPPORTED_CURRENCIES there), so the transport model pins only what
# is decidable without the user's rates. Goal identity is the NAME string —
# goal names never travel in URL paths (spaces/slashes).

_SAVINGS_NAME_FIELD = Field(min_length=1, max_length=120)

# Notes are display text: 500 chars is a generous transport bound (every
# legacy note fits; the wire must never persist a 200k payload). Shared by
# the 5D savings and 5E term bodies (backlog #46).
_SAVINGS_NOTES_FIELD = Field(default="", max_length=500)


class SavingsInitialDeposit(BaseModel):
    """The create-by-first-deposit payload (legacy mechanism: the entry
    form's first deposit creates the goal)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount: float = Field(gt=0)
    currency: str | None = Field(default=None, min_length=1, max_length=12)
    date: _iso_date | None = None
    notes: str = _SAVINGS_NOTES_FIELD


class SavingsGoalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = _SAVINGS_NAME_FIELD
    initial_deposit: SavingsInitialDeposit
    target_amount: float | None = Field(default=None, gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    interest_rate_pct: float = Field(default=0.0, ge=0, le=100)


class SavingsDepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = _SAVINGS_NAME_FIELD
    amount: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    date: _iso_date | None = None
    notes: str = _SAVINGS_NOTES_FIELD
    target_amount: float | None = Field(default=None, gt=0)


class SavingsWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = _SAVINGS_NAME_FIELD
    amount: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    date: _iso_date | None = None
    notes: str = _SAVINGS_NOTES_FIELD


class SavingsRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old_name: str = _SAVINGS_NAME_FIELD
    new_name: str = _SAVINGS_NAME_FIELD


class SavingsArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_name: str = _SAVINGS_NAME_FIELD


# ── Wave 5E-1: savings terms & interest request bodies ────────────────────────
# Same transport-only philosophy as the 5D bodies above: bounds decidable
# without the user's rates live here, everything else is SERVICE-level with
# the delegate's exact messages. Decision (b): NO early_annual_rate field —
# legacy leaves it NULL (extra="forbid" makes any attempt a VALIDATION_ERROR).
# A term edit is in savings_edits.py: it also moves the money of the goal.

class TermOpenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    goal_name: str = _SAVINGS_NAME_FIELD
    # Emptiness is SERVICE-level so the FIN-04 exact message surfaces
    # ("The term account needs a name."); only the display cap lives here.
    name: str = Field(max_length=120)
    amount: float = Field(gt=0)
    currency: str = Field(default="EUR", min_length=1, max_length=12)
    annual_rate_pct: float
    start_date: _iso_date
    maturity_date: _iso_date
    notes: str = _SAVINGS_NOTES_FIELD


class TermActionRequest(BaseModel):
    """Empty marker body for the settle/archive/restore actions ({}): the
    account id travels in the path (ids-only, 5D conventions)."""

    model_config = ConfigDict(extra="forbid")


class InterestPostRequest(BaseModel):
    """asof omitted = the delegate's default (end of the previous month)."""

    model_config = ConfigDict(extra="forbid")

    asof: _iso_date | None = None


class PlanResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: PeriodResponse
    unallocated_eur: float
    budget_total_eur: float
    budget_spent_eur: float
    budget_remaining_eur: float
    budgets: list[BudgetItem] = Field(max_length=100)
    savings_goals: list[SavingsGoal] = Field(max_length=100)
    recurring_monthly_total_eur: float
    recurring: list[RecurringItem] = Field(max_length=100)
    debt: DebtSummary
    big_purchases: list[BigPurchaseItem] = Field(max_length=100)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _big_purchases(frame: pd.DataFrame, limit: int) -> list[BigPurchaseItem]:
    if frame is None or frame.empty:
        return []
    out = []
    for _, row in frame.head(limit).iterrows():
        out.append(BigPurchaseItem(
            id=str(row.get("id") or ""),
            name=str(row.get("name") or ""),
            category=str(row.get("category") or ""),
            price_eur=_number(row.get("price_eur")),
            status=str(row.get("status") or ""),
            importance=str(row.get("importance") or ""),
            funding_source=str(row.get("funding_source") or "unallocated"),
        ))
    return out


def _budget_error(exc: budget_commands.BudgetCommandError
                  | PlanCommandError) -> HTTPException:
    """Map typed service rejections onto the project error envelope."""
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _savings_error(
        exc: savings_commands.SavingsCommandError
        | PlanCommandError) -> HTTPException:
    """Map typed savings rejections onto the project error envelope
    (status + {"code", "message"[, "details"]} detail verbatim)."""
    return HTTPException(status_code=exc.status, detail=exc.detail)


# MutationResponse.affected_ids caps the WIRE list at 10 — but a single
# mutation can legitimately touch more rows than that (archiving a goal with
# years of deposits soft-deletes every live row, and rows per goal are
# server-side unbounded). The route helper therefore truncates to the cap and
# surfaces the true row count in the message: a committed mutation must never
# fail RESPONSE validation (a 500 after the write — replayed forever via the
# stored idempotency outcome). Truncation is deterministic, so a stored
# replay renders byte-identically.
_MUTATION_IDS_CAP = 10  # == MutationResponse.affected_ids max_length


def _mutation_response(
        outcome: budget_commands.BudgetSaveOutcome
        | savings_commands.SavingsOutcome,
        message: str) -> MutationResponse:
    affected = list(outcome.affected_ids)
    total = len(affected)
    if total > _MUTATION_IDS_CAP:
        message = f"{message} {total} rows affected in total."
        affected = affected[:_MUTATION_IDS_CAP]
    return MutationResponse(changed=bool(outcome.changed),
                            revision=outcome.revision,
                            affected_ids=affected,
                            message=message)


def register_plan_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so the read-only bare-app tests can
    # keep the two-argument registration; app.py always passes the real
    # CSRF guard for the mutating budget routes below.
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/plan", response_model=PlanResponse, responses=_ERROR_RESPONSES)
    def plan(
        period: str = Query("current", max_length=20),
        limit: int = Query(50, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> PlanResponse:
        uid = int(user["user_id"])
        selected = _period(period)
        summary = finance.get_expense_summary(uid, period)
        budget_actual = finance.get_budget_vs_actual(
            uid, selected.start.year, selected.start.month,
        )
        budgets = [
            BudgetItem(
                category=str(category),
                budgeted_eur=_number(values.get("budgeted_eur")),
                actual_eur=_number(values.get("actual_eur")),
                remaining_eur=round(_number(values.get("remaining_eur")), 2),
                utilization=round(
                    _number(values.get("actual_eur")) /
                    _number(values.get("budgeted_eur"))
                    if _number(values.get("budgeted_eur")) > 0 else 0.0, 4,
                ),
            )
            for category, values in list(budget_actual.items())[:limit]
        ]
        savings = [
            SavingsGoal(
                goal_name=str(goal.get("goal_name") or ""),
                balance_eur=_number(goal.get("balance_eur")),
                target_eur=_number(goal.get("target_eur")),
                progress=round(
                    _number(goal.get("balance_eur")) /
                    _number(goal.get("target_eur"))
                    if _number(goal.get("target_eur")) > 0 else 0.0, 4,
                ),
                interest_rate_pct=_number(goal.get("interest_rate_pct")),
            )
            for goal in finance.get_savings_summary(uid)["goals"][:limit]
        ]
        recurring = finance.recurring_costs(uid, limit=limit)
        recurring_items = [
            RecurringItem(
                description=str(item.get("description") or ""),
                category=str(item.get("category") or ""),
                amount_eur=_number(item.get("amount_eur")),
            )
            for item in recurring["bills"]
        ]
        debt = finance.get_debt_summary(uid)
        debt_summary = DebtSummary(**debt)
        return PlanResponse(
            period=selected,
            unallocated_eur=round(finance.unallocated_funds_eur(uid), 2),
            budget_total_eur=_number(summary.get("budget_total_eur")),
            budget_spent_eur=_number(summary.get("budget_spent_eur")),
            budget_remaining_eur=_number(summary.get("budget_remaining_eur")),
            budgets=budgets,
            savings_goals=savings,
            recurring_monthly_total_eur=_number(recurring["monthly_total_eur"]),
            recurring=recurring_items,
            debt=debt_summary,
            big_purchases=_big_purchases(db.get_big_purchases(uid), limit),
        )

    # ── Wave 5C-1: bounded budget entry ──────────────────────────────────────

    @router.get("/plan/budgets", response_model=BudgetRowsResponse,
                responses=_ERROR_RESPONSES)
    def budget_rows(
        year: int | None = Query(default=None),
        month: int | None = Query(default=None),
        all_months: bool = Query(default=False),
        user: dict[str, Any] = Depends(current_user),
    ) -> BudgetRowsResponse:
        uid = int(user["user_id"])
        rows = budget_commands.list_budget_rows(
            uid, year=year, month=month, all_months=all_months,
            limit=_MAX_BUDGET_ROWS)
        overall_budget = db.get_settings(uid).get("monthly_budget")
        return BudgetRowsResponse(
            rows=[BudgetRow(**row) for row in rows],
            overall_budget_eur=_number(overall_budget),
            overall_budget_revision=budget_commands.overall_budget_revision(
                overall_budget),
            month_spent_eur=_number(
                finance.get_expense_summary(uid)["spent_eur"]))

    @router.get("/plan/budgets/suggestions",
                response_model=list[BudgetSuggestion],
                responses=_ERROR_RESPONSES)
    def budget_suggestions(user: dict[str, Any] = Depends(current_user)):
        """Monthly amounts from the last six months with expenses, as on the
        legacy page. Nothing is saved."""
        import forecasting
        suggested = forecasting.suggest_budgets(
            db.get_expenses(int(user["user_id"])))
        return [BudgetSuggestion(category=str(category), amount_eur=amount)
                for category, amount in sorted(suggested.items())]

    @router.post("/plan/budgets", response_model=MutationResponse,
                 responses=_MUTATION_ERROR_RESPONSES)
    def upsert_budget(
        body: BudgetUpsertRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        # The service owns the ENTIRE idempotency lifecycle: the replay /
        # key-reuse decision runs BEFORE any validation inside it, so a
        # committed retry replays even if the FX rates or the live taxonomy
        # moved on since the first attempt.
        try:
            outcome = budget_commands.upsert_budget(
                int(user["user_id"]),
                year=body.year, month=body.month,
                category=body.category, subcategory=body.subcategory,
                amount=body.amount, currency=body.currency,
                if_match=if_match, idempotency_key=idempotency_key)
        except (budget_commands.BudgetCommandError,
                PlanCommandError) as exc:
            raise _budget_error(exc) from exc
        return _mutation_response(outcome, "Budget saved.")

    @router.post("/plan/budgets/overall", response_model=MutationResponse,
                 responses=_MUTATION_ERROR_RESPONSES)
    def set_overall_budget(
        body: OverallBudgetRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = budget_commands.set_overall_budget(
                int(user["user_id"]), amount=body.amount,
                currency=body.currency, if_match=if_match,
                idempotency_key=idempotency_key)
        except (budget_commands.BudgetCommandError,
                PlanCommandError) as exc:
            raise _budget_error(exc) from exc
        # The client branches on these messages (cleared vs saved); a
        # replay of the same payload lands in the same branch.
        message = ("Overall monthly budget cleared."
                   if body.amount == 0
                   else "Overall monthly budget saved.")
        return _mutation_response(outcome, message)

    @router.delete("/plan/budgets/{budget_id}", response_model=MutationResponse,
                   responses=_MUTATION_ERROR_RESPONSES)
    def delete_budget(
        budget_id: RowId,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = budget_commands.delete_budget_checked(
                int(user["user_id"]), budget_id,
                if_match=if_match, idempotency_key=idempotency_key)
        except (budget_commands.BudgetCommandError,
                PlanCommandError) as exc:
            raise _budget_error(exc) from exc
        return _mutation_response(outcome, "Budget deleted.")

    # ── Wave 5D-1: savings core money flows ────────────────────────────────
    # Thin handlers: the service owns the ENTIRE idempotency lifecycle
    # (pre-validation replay → claim-first → release-on-failure) and every
    # durable write; this module holds no sessions and no ORM references.
    # FX stays server-side: the idempotency hash covers the CLIENT payload
    # (native amount + currency) only — never FX-derived EUR values.

    @router.get("/plan/savings/goals", response_model=SavingsGoalsResponse,
                responses=_ERROR_RESPONSES)
    def savings_goal_rows(
        limit: int = Query(100, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> SavingsGoalsResponse:
        data = savings_commands.list_goals(int(user["user_id"]), limit=limit)
        return SavingsGoalsResponse(
            goals=[SavingsGoalItem(**goal) for goal in data["goals"]],
            total_balance_eur=data["total_balance_eur"],
            interest_total_eur=data["interest_total_eur"],
            unallocated_eur=data["unallocated_eur"],
        )

    @router.post("/plan/savings/goals", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def create_savings_goal(
        body: SavingsGoalCreateRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.create_goal(
                int(user["user_id"]), goal_name=body.goal_name,
                initial_amount=body.initial_deposit.amount,
                target_amount=body.target_amount, currency=body.currency,
                interest_rate_pct=body.interest_rate_pct,
                initial_currency=body.initial_deposit.currency,
                initial_date=body.initial_deposit.date,
                initial_notes=body.initial_deposit.notes,
                idempotency_key=idempotency_key)
        except savings_commands.SavingsCommandError as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Goal created.")

    @router.post("/plan/savings/goals/rename", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def rename_savings_goal(
        body: SavingsRenameRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.rename_goal(
                int(user["user_id"]), old_name=body.old_name,
                new_name=body.new_name, if_match=if_match,
                idempotency_key=idempotency_key)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Goal renamed.")

    @router.post("/plan/savings/goals/archive",
                 response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def archive_savings_goal(
        body: SavingsArchiveRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.archive_goal(
                int(user["user_id"]), goal_name=body.goal_name,
                if_match=if_match, idempotency_key=idempotency_key)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Goal archived.")

    @router.post("/plan/savings/deposit", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def deposit_savings(
        body: SavingsDepositRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.deposit(
                int(user["user_id"]), goal_name=body.goal_name,
                amount=body.amount, currency=body.currency,
                entry_date=body.date, notes=body.notes,
                target_amount=body.target_amount,
                idempotency_key=idempotency_key)
        except savings_commands.SavingsCommandError as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Deposit saved.")

    @router.post("/plan/savings/withdraw", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def withdraw_savings(
        body: SavingsWithdrawRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.withdraw(
                int(user["user_id"]), goal_name=body.goal_name,
                amount=body.amount, currency=body.currency,
                entry_date=body.date, notes=body.notes,
                idempotency_key=idempotency_key)
        except savings_commands.SavingsCommandError as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Withdrawal saved.")

    @router.post("/plan/savings/rows/{savings_id}/restore",
                 response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def restore_savings_row(
        savings_id: str,
        confirmed: bool = False,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.restore_row(
                int(user["user_id"]), savings_id,
                if_match=if_match, idempotency_key=idempotency_key,
                confirmed=confirmed)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Row restored.")

    # ── Wave 5E-1: savings terms & interest ────────────────────────────────
    # Thin handlers, same 5D conventions: the service wrappers own the
    # ENTIRE idempotency lifecycle (claim-first, default release-on-error,
    # 5E-0b post-commit latch) and every durable write. Account ids travel
    # in the path; FX never enters an idempotency hash.

    @router.get("/plan/savings/terms", response_model=TermsResponse,
                responses=_ERROR_RESPONSES)
    def savings_terms(
        limit: int = Query(100, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> TermsResponse:
        data = savings_commands.list_terms(int(user["user_id"]), limit=limit)
        return TermsResponse(
            terms=[TermItem(**term) for term in data["terms"]],
            locked_eur=data["locked_eur"],
            count=data["count"],
        )

    @router.post("/plan/savings/terms", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def open_savings_term(
        body: TermOpenRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.open_term(
                int(user["user_id"]), goal_name=body.goal_name,
                name=body.name, amount=body.amount, currency=body.currency,
                annual_rate_pct=body.annual_rate_pct,
                start_date=body.start_date, maturity_date=body.maturity_date,
                notes=body.notes, idempotency_key=idempotency_key)
        except savings_commands.SavingsCommandError as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Term deposit opened.")

    @router.post("/plan/savings/terms/{account_id}/settle",
                 response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def settle_savings_term(
        account_id: str,
        body: TermActionRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.settle_term(
                int(user["user_id"]), account_id,
                if_match=if_match, idempotency_key=idempotency_key)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Term deposit settled.")

    @router.post("/plan/savings/terms/{account_id}/archive",
                 response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def archive_savings_term(
        account_id: str,
        body: TermActionRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.archive_term(
                int(user["user_id"]), account_id,
                if_match=if_match, idempotency_key=idempotency_key)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Term deposit archived.")

    @router.post("/plan/savings/terms/{account_id}/restore",
                 response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def restore_savings_term(
        account_id: str,
        body: TermActionRequest,
        if_match: str | None = _IF_MATCH,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.restore_term(
                int(user["user_id"]), account_id,
                if_match=if_match, idempotency_key=idempotency_key)
        except (savings_commands.SavingsCommandError,
                PlanCommandError) as exc:
            raise _savings_error(exc) from exc
        return _mutation_response(outcome, "Term deposit restored.")

    @router.post("/plan/savings/interest/post", response_model=MutationResponse,
                 responses=_SAVINGS_MUTATION_ERROR_RESPONSES)
    def post_savings_interest(
        body: InterestPostRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = savings_commands.post_interest(
                int(user["user_id"]), asof=body.asof,
                idempotency_key=idempotency_key)
        except savings_commands.SavingsCommandError as exc:
            raise _savings_error(exc) from exc
        # The client branches on these messages (posted vs nothing due); a
        # replay of the same payload lands in the same branch.
        message = "Interest posted." if outcome.changed else "No interest due."
        return _mutation_response(outcome, message)

    api.include_router(router)
