"""Small, read-only Home and Activity API slice for the native desktop app."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from domain.periods import month_weights
from services import finance_queries as finance
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse} for status in (401, 404, 405, 422, 500)}


class PeriodResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date
    end_exclusive: date


class KPI(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Literal["safe_to_spend", "income", "expenditure", "plan_progress"]
    value: float


class ExpenseRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    date: date
    category: str
    subcategory: str = ""
    description: str = ""
    amount_eur: float
    currency: str = "EUR"


class AttentionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    message: str
    amount_eur: float


class ExpenseListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int
    total_eur: float
    expenses: list[ExpenseRow]
    period: PeriodResponse


class HistoryRow(ExpenseRow):
    """A row of the Activity history. ``revision`` goes back as If-Match."""

    date: date | None
    amount: float
    notes: str
    revision: str


class HistoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    offset: int
    items: list[HistoryRow]


class HomeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: PeriodResponse
    kpis: list[KPI] = Field(max_length=4)
    attention_items: list[AttentionItem] = Field(max_length=20)
    recent_activity: list[ExpenseRow] = Field(max_length=10)


class SparklineSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    income: list[float] = Field(max_length=7)
    expenses: list[float] = Field(max_length=7)


class CategoryTotal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    amount_eur: float


class BudgetVsActualRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    budget_eur: float
    actual_eur: float
    status: Literal["over", "near", "on_track"]
    budget_months: int


class MonthlyTrendPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str
    income_eur: float
    expenses_eur: float
    savings_eur: float


class SavingsBalancePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    balance_eur: float


class SavingsBalanceGoal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str
    series: list[SavingsBalancePoint]


class AllocationSlice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    amount_eur: float


class TopExpense(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    description: str
    category: str
    amount: float
    currency: str = "EUR"
    amount_eur: float


class HomeChartsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: PeriodResponse
    savings_target_pct: float
    savings_goal_pct: float
    sparklines: SparklineSet
    category_totals: list[CategoryTotal]
    budget_vs_actual: list[BudgetVsActualRow]
    monthly_trend: list[MonthlyTrendPoint]
    savings_balance: list[SavingsBalanceGoal]
    allocation: list[AllocationSlice]
    top_expenses: list[TopExpense]


def _period(month: str) -> PeriodResponse:
    try:
        start, end = finance.month_bounds(month)
    except (ValueError, OverflowError) as exc:
        # Structured detail so the envelope handler surfaces a stable code
        # (and the reason) instead of the generic HTTP_ERROR fallback.
        # OverflowError: month_period's end-of-month arithmetic
        # (domain/periods.py:62) overflows date.max for e.g. "9999-12";
        # converted here — same shape as parse_chart_period
        # (services/finance_queries.py:751-756) — so every route sharing
        # _period returns 422 PERIOD_INVALID instead of leaking a 500.
        raise HTTPException(status_code=422, detail={
            "code": "PERIOD_INVALID", "message": str(exc)}) from exc
    return PeriodResponse(start=start, end_exclusive=end)


def chart_period(spec: str) -> finance.Period:
    try:
        return finance.parse_chart_period(spec)
    except ValueError as exc:
        # Same structured envelope pattern as _period() above so the
        # handler surfaces PERIOD_INVALID instead of the generic fallback.
        raise HTTPException(status_code=422, detail={
            "code": "PERIOD_INVALID", "message": str(exc)}) from exc


def _expense_rows(frame: pd.DataFrame) -> list[ExpenseRow]:
    if frame is None or frame.empty:
        return []
    rows = []
    for _, row in frame.iterrows():
        value = row.get("date")
        if pd.isna(value):
            continue
        rows.append(ExpenseRow(
            id=str(row.get("id", "")),
            date=value.date() if hasattr(value, "date") else value,
            category=str(row.get("category") or ""),
            subcategory=str(row.get("subcategory") or ""),
            description=str(row.get("description") or ""),
            amount_eur=float(row.get("amount_eur") or 0.0),
            currency=str(row.get("currency") or "EUR"),
        ))
    return rows


def register_home_activity_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/home", response_model=HomeResponse, responses=_ERROR_RESPONSES)
    def home(period: str = Query("current", max_length=30),
             user: dict[str, Any] = Depends(current_user)) -> HomeResponse:
        uid = int(user["user_id"])
        selected = chart_period(period)
        expenses = finance._period_frame(db.get_expenses(uid), selected)
        income = finance._period_frame(db.get_income(uid), selected)
        budget_rows = db.get_budgets(uid)
        budgets = finance.budget_vs_actual_for_period(budget_rows, expenses, selected)
        spent = float(finance._sum_col(expenses, "amount_eur"))
        months = sum(weight for _, _, weight in month_weights(selected))
        overall = float(db.get_settings(uid).get("monthly_budget") or 0.0) * months
        budget, budget_spent = finance.budget_total_and_spent(
            finance.effective_category_budgets_for_period(budget_rows, selected),
            expenses if overall > 0 else finance.expenses_in_budgeted_months(
                budget_rows, expenses, selected), overall)
        progress = round(budget_spent / budget, 4) if budget > 0 else 0.0
        attention = [
            AttentionItem(
                category=row["category"],
                message=("Budget exceeded" if row["status"] == "over"
                         else "Close to the budget, left to spend"),
                amount_eur=round(abs(row["budget_eur"] - row["actual_eur"]), 2))
            for row in sorted(budgets, key=lambda row: row["status"], reverse=True)
            if row["status"] != "on_track"
        ][:20]
        return HomeResponse(
            period=PeriodResponse(start=selected.start,
                                  end_exclusive=selected.end_exclusive),
            kpis=[
                KPI(key="safe_to_spend", value=float(finance.unallocated_funds_eur(uid))),
                KPI(key="income", value=float(finance._sum_col(income, "actual_eur"))),
                KPI(key="expenditure", value=spent),
                KPI(key="plan_progress", value=progress),
            ],
            attention_items=attention,
            recent_activity=_expense_rows(
                expenses.sort_values("date", ascending=False).head(10)),
        )

    @router.get("/activity/expenses", response_model=ExpenseListResponse, responses=_ERROR_RESPONSES)
    def expenses(period: str = Query("current", max_length=20),
                 category: str | None = Query(None, max_length=80),
                 limit: int = Query(20, ge=1, le=100),
                 user: dict[str, Any] = Depends(current_user)) -> ExpenseListResponse:
        uid = int(user["user_id"])
        selected = _period(period)
        result = finance.list_expenses(uid, period, category=category, limit=limit)
        return ExpenseListResponse(count=int(result["count"]),
                                   total_eur=float(result["total_eur"]),
                                   expenses=_expense_rows(result["expenses"]),
                                   period=selected)

    @router.get("/activity/history", response_model=HistoryResponse,
                responses=_ERROR_RESPONSES)
    def history(search: str = Query("", max_length=240),
                category: list[str] = Query([], max_length=100),
                currency: list[str] = Query([], max_length=50),
                deleted: bool = False,
                limit: int = Query(50, ge=1, le=100),
                offset: int = Query(0, ge=0),
                user: dict[str, Any] = Depends(current_user)):
        return finance.expense_history(
            int(user["user_id"]), search=search, categories=category,
            currencies=currency, deleted=deleted, limit=limit, offset=offset)

    @router.get("/home/charts", response_model=HomeChartsResponse, responses=_ERROR_RESPONSES)
    def home_charts(period: str = Query("current", max_length=30),
                    user: dict[str, Any] = Depends(current_user)) -> HomeChartsResponse:
        """Chart payloads for the desktop home screen.

        Read-only: web_current_user session auth, no CSRF (no
        mutation). Personal scope only — household pooling is out of scope
        for charts, matching the /home slice. The period grammar
        ('current' | 'last' | 'YYYY-MM' | 'YYYY-Q[1-4]' | 'YYYY') and all
        aggregation semantics live in services.finance_queries; this route
        only validates the orchestrator's dict against HomeChartsResponse.
        """
        uid = int(user["user_id"])
        return HomeChartsResponse(**finance.home_chart_data(uid, chart_period(period)))

    api.include_router(router)
