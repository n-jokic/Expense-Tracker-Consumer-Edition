"""Deterministic, user-scoped Insights data for the native desktop client."""

from __future__ import annotations

from datetime import date as Date
import math
from typing import Any, Callable, Literal

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

import db
import llm
from domain.money import get_rates
from forecasting import detect_anomalies
from services import finance_queries as finance
from services.insight_cards import insight_cards
from ui.formatting import fmt
from .contracts import ErrorResponse
from .home_activity import PeriodResponse, _period

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}


class TrendResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_eur: float
    previous_eur: float
    change_pct: float
    direction: str = Field(max_length=8)


class DailySpendingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    through: Date
    previous_start: Date
    previous_eur: list[float] = Field(min_length=28, max_length=31)
    current_eur: list[float] = Field(min_length=1, max_length=31)


class CategoryInsight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(max_length=80)
    amount_eur: float


class ExpenseInsight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    date: Date
    description: str = Field(max_length=240)
    category: str = Field(max_length=80)
    amount_eur: float


class ModelMetrics(BaseModel):
    """Backtest error of one candidate model, in EUR and percent."""

    model_config = ConfigDict(extra="forbid")

    model: str
    mae_eur: float | None
    smape_pct: float | None
    bias_eur: float | None


class ForecastResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_eur: float | None = None
    lower_eur: float | None = None
    upper_eur: float | None = None
    fallback: bool
    history_months: int = Field(ge=0)
    selected_model: str = Field(max_length=32)
    selection_reason: str = Field(max_length=240)
    backtest_origins: int = Field(ge=0)
    metrics: list[ModelMetrics]
    by_category: list[CategoryInsight]


class AnomalyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date | None = None
    description: str = Field(default="", max_length=240)
    category: str = Field(default="", max_length=80)
    amount_eur: float
    anomaly_score: float
    severity: str = Field(max_length=16)
    reasons: list[str] = Field(max_length=5)


class ForecastDepthResponse(BaseModel):
    """Salary-cycle projection (Wave-8D) — the legacy forecast page: cycle
    anchor, projection with its range, fixed/discretionary split, the budget
    verdict, and the monthly salary for the savings scenario."""

    model_config = ConfigDict(extra="forbid")

    cycle_start: Date
    cycle_end: Date
    cycle_anchored: bool
    days_in_period: int = Field(ge=0)
    days_elapsed: int = Field(ge=0)
    days_remaining: int = Field(ge=0)
    spent_so_far_eur: float
    daily_avg_eur: float
    projected_total_eur: float
    lower_eur: float
    upper_eur: float
    band_basis: str = Field(max_length=24)
    # The method that was used: "model" needs history and falls back.
    method: Literal["average", "recent", "model"]
    salary_eur: float
    fixed_eur: float
    discretionary_eur: float
    under_fixed: bool
    budget_total_eur: float
    on_track: bool
    over_under_eur: float
    target_per_day_eur: float


class SubscriptionBill(BaseModel):
    """An active recurring bill of the same merchant as a subscription."""

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str
    category: str
    due_day: int | None
    start_month: str | None
    amount: float
    currency: str
    amount_eur: float
    same_price: bool


class SubscriptionWatchResponse(BaseModel):
    """Subscription-watch row (Wave-8D) of the legacy Insights page. The page
    adds one to the recurring bills with POST /plan/recurring."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(max_length=240)
    category: str = Field(default="", max_length=80)
    amount_eur: float
    price: float
    price_currency: str
    monthly_price: float
    monthly_eur: float
    bills: list[SubscriptionBill]
    months_seen: int = Field(ge=0)
    avg_gap_days: float
    cadence: str = Field(max_length=16)
    amount_change_pct: float
    price_change_narrative: str | None = Field(default=None, max_length=240)
    last_date: Date


class InsightCard(BaseModel):
    """One observation; ``**`` in the text marks bold."""

    model_config = ConfigDict(extra="forbid")

    severity: Literal["success", "info", "warning", "error"]
    text: str


class CategoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    current_eur: float
    previous_eur: float
    change_pct: float
    direction: Literal["up", "down", "same"]


class InsightsOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cards: list[InsightCard]
    categories: list[CategoryChange]


class InsightsSummaryResponse(BaseModel):
    """The AI text, or why there is none."""

    model_config = ConfigDict(extra="forbid")

    summary: str | None = None
    message: str | None = None


class InsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: PeriodResponse
    trend: TrendResponse
    top_categories: list[CategoryInsight] = Field(max_length=10)
    unusual_expenses: list[ExpenseInsight] = Field(max_length=10)
    forecast: ForecastResponse
    anomalies: list[AnomalyResponse] = Field(max_length=10)
    forecast_depth: ForecastDepthResponse | None = None
    subscriptions: list[SubscriptionWatchResponse] = Field(
        default_factory=list, max_length=10)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _expense_insights(frame: pd.DataFrame, limit: int) -> list[ExpenseInsight]:
    if frame is None or frame.empty:
        return []
    result = []
    for _, row in frame.head(limit).iterrows():
        value = row.get("date")
        if value is None or pd.isna(value):
            continue
        result.append(ExpenseInsight(
            id=str(row.get("id") or ""),
            date=value.date() if hasattr(value, "date") else value,
            description=str(row.get("description") or ""),
            category=str(row.get("category") or ""),
            amount_eur=_number(row.get("amount_eur")),
        ))
    return result


def _forecast(value: dict[str, Any]) -> ForecastResponse:
    return ForecastResponse(
        total_eur=_number(value.get("total")) if value.get("total") is not None else None,
        lower_eur=_number(value.get("lower")) if value.get("lower") is not None else None,
        upper_eur=_number(value.get("upper")) if value.get("upper") is not None else None,
        fallback=bool(value.get("fallback")),
        history_months=max(int(value.get("history_months") or 0), 0),
        selected_model=str(value.get("selected_model") or "baseline"),
        selection_reason=str(value.get("selection_reason") or ""),
        backtest_origins=int(value.get("backtest_origins") or 0),
        metrics=[ModelMetrics(
            model=name, mae_eur=item["mae"], smape_pct=item["smape"],
            bias_eur=item["bias"])
            for name, item in (value.get("model_metrics") or {}).items()],
        by_category=[
            CategoryInsight(category=str(category), amount_eur=_number(amount))
            for category, amount in sorted(
                (value.get("by_category") or {}).items(),
                key=lambda pair: -pair[1])],
    )


def _anomalies(user_id: int, limit: int) -> list[AnomalyResponse]:
    try:
        rows = finance.anomalies(user_id, limit=limit)
    except Exception:
        return []
    result = []
    for row in rows[:limit]:
        raw_date = row.get("date")
        parsed_date = raw_date.date() if hasattr(raw_date, "date") else raw_date
        result.append(AnomalyResponse(
            date=parsed_date,
            description=str(row.get("description") or ""),
            category=str(row.get("category") or ""),
            amount_eur=_number(row.get("amount_eur")),
            anomaly_score=_number(row.get("anomaly_score")),
            severity=str(row.get("severity") or "medium"),
            reasons=[str(reason) for reason in (row.get("reasons") or [])[:5]],
        ))
    return result


def _forecast_depth(user_id: int, method: str = "average"
                    ) -> ForecastDepthResponse | None:
    try:
        value = finance.forecast_depth(user_id, method=method)
    except Exception:
        return None
    if not value:
        return None
    return ForecastDepthResponse(
        cycle_start=value["cycle_start"],
        cycle_end=value["cycle_end"],
        cycle_anchored=bool(value.get("cycle_anchored")),
        days_in_period=max(int(value.get("days_in_period") or 0), 0),
        days_elapsed=max(int(value.get("days_elapsed") or 0), 0),
        days_remaining=max(int(value.get("days_remaining") or 0), 0),
        spent_so_far_eur=_number(value.get("spent_so_far_eur")),
        daily_avg_eur=_number(value.get("daily_avg_eur")),
        projected_total_eur=_number(value.get("projected_total_eur")),
        lower_eur=_number(value.get("lower_eur")),
        upper_eur=_number(value.get("upper_eur")),
        band_basis=str(value.get("band_basis") or "naive_15pct"),
        method=value["method"],
        salary_eur=_number(value.get("salary_eur")),
        fixed_eur=_number(value.get("fixed_eur")),
        discretionary_eur=_number(value.get("discretionary_eur")),
        under_fixed=bool(value.get("under_fixed")),
        budget_total_eur=_number(value.get("budget_total_eur")),
        on_track=bool(value.get("on_track")),
        over_under_eur=_number(value.get("over_under_eur")),
        target_per_day_eur=_number(value.get("target_per_day_eur")),
    )


def _subscriptions(user_id: int, limit: int) -> list[SubscriptionWatchResponse]:
    try:
        rows = finance.subscriptions(user_id, limit=limit)
    except Exception:
        return []
    result = []
    for row in rows[:limit]:
        raw_date = row.get("last_date")
        parsed_date = raw_date.date() if hasattr(raw_date, "date") else raw_date
        narrative = row.get("price_change_narrative")
        result.append(SubscriptionWatchResponse(
            description=str(row.get("description") or ""),
            category=str(row.get("category") or ""),
            amount_eur=_number(row.get("amount_eur")),
            price=_number(row.get("price")),
            price_currency=str(row.get("price_currency") or "EUR"),
            monthly_price=_number(row.get("monthly_price")),
            monthly_eur=_number(row.get("monthly_eur")),
            bills=[SubscriptionBill(**{**bill, "amount": _number(bill["amount"]),
                                       "amount_eur": _number(bill["amount_eur"])})
                   for bill in row.get("bills") or []],
            months_seen=max(int(row.get("months_seen") or 0), 0),
            avg_gap_days=_number(row.get("avg_gap_days")),
            cadence=str(row.get("cadence") or ""),
            amount_change_pct=_number(row.get("amount_change_pct")),
            price_change_narrative=(str(narrative) if narrative is not None
                                    else None),
            last_date=parsed_date,
        ))
    return result


def register_insights_routes(api, current_user: Callable[..., dict[str, Any]],
                             require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/insights", response_model=InsightsResponse, responses=_ERROR_RESPONSES)
    def insights(
        period: str = Query("current", max_length=20),
        limit: int = Query(5, ge=1, le=10),
        user: dict[str, Any] = Depends(current_user),
    ) -> InsightsResponse:
        uid = int(user["user_id"])
        selected = _period(period)
        summary = finance.month_over_month(
            db.get_expenses(uid), "amount_eur",
            selected.start.year, selected.start.month,
        )
        breakdown = finance.get_category_breakdown(
            uid, selected.start.year, selected.start.month,
        )
        top = [
            CategoryInsight(category=str(category), amount_eur=_number(amount))
            for category, amount in sorted(
                breakdown.items(), key=lambda pair: float(pair[1]), reverse=True,
            )[:limit]
        ]
        expenses = db.get_expenses(uid)
        unusual = _expense_insights(finance.unusual_expenses(expenses), limit)
        return InsightsResponse(
            period=selected,
            trend=TrendResponse(
                current_eur=_number(summary.get("current")),
                previous_eur=_number(summary.get("previous")),
                change_pct=_number(summary.get("change_pct")),
                direction=str(summary.get("trend") or "same"),
            ),
            top_categories=top,
            unusual_expenses=unusual,
            forecast=_forecast(finance.forecast(uid)),
            anomalies=_anomalies(uid, limit),
            forecast_depth=_forecast_depth(uid),
            subscriptions=_subscriptions(uid, limit),
        )

    @router.get("/insights/daily", response_model=DailySpendingResponse,
                responses=_ERROR_RESPONSES)
    def daily(user: dict[str, Any] = Depends(current_user)) -> DailySpendingResponse:
        return DailySpendingResponse(**finance.daily_spending(int(user["user_id"]), Date.today()))

    @router.get("/insights/cycle",
                response_model=ForecastDepthResponse | None,
                responses=_ERROR_RESPONSES)
    def cycle_forecast(
        method: Literal["average", "recent", "model"] = Query("average"),
        user: dict[str, Any] = Depends(current_user),
    ) -> ForecastDepthResponse | None:
        """The salary-cycle section of /insights with another method."""
        return _forecast_depth(int(user["user_id"]), method)

    @router.get("/insights/overview", response_model=InsightsOverviewResponse,
                responses=_ERROR_RESPONSES)
    def overview(user: dict[str, Any] = Depends(current_user)
                 ) -> InsightsOverviewResponse:
        """The legacy page's insight cards and its category comparison. Both
        are about the current month."""
        uid, today = int(user["user_id"]), Date.today()
        expenses = db.get_expenses(uid)
        settings = db.get_settings(uid) or {}
        currency, rates = settings.get("default_currency") or "EUR", get_rates(settings)
        cards = insight_cards(
            expenses, db.get_income(uid), db.get_savings(uid),
            settings, db.get_recurring(uid),
            db.get_loans(uid), detect_anomalies(expenses),
            lambda eur: fmt(eur, currency, rates))
        categories = []
        for category in ([] if expenses.empty else expenses["category"].unique()):
            change = finance.month_over_month(
                expenses[expenses["category"] == category], "amount_eur",
                today.year, today.month)
            categories.append(CategoryChange(
                category=str(category), current_eur=change["current"],
                previous_eur=change["previous"],
                change_pct=change["change_pct"], direction=change["trend"]))
        return InsightsOverviewResponse(
            cards=[InsightCard(severity=kind, text=text) for kind, text in cards],
            categories=categories)

    @router.post("/insights/summary", response_model=InsightsSummaryResponse,
                 responses=_ERROR_RESPONSES | {403: {"model": ErrorResponse}})
    def summary(user: dict[str, Any] = Depends(require_csrf)
                ) -> InsightsSummaryResponse:
        """A short AI text about this month. It can send figures to the API
        provider, so it runs only when the user asks for it."""
        uid, today = int(user["user_id"]), Date.today()
        settings = db.get_settings(uid) or {}
        try:
            text = llm.generate_narrative(finance.build_narrative_stats(
                db.get_expenses(uid), settings, today.year, today.month), settings)
        except Exception:
            text = None
        if text:
            return InsightsSummaryResponse(summary=text)
        return InsightsSummaryResponse(
            message=llm.local_diagnostic()
            or "No summary was written. Check the provider in Settings → "
               "AI assistant.")

    api.include_router(router)
