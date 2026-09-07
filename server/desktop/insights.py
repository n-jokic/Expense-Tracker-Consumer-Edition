"""Deterministic, user-scoped Insights data for the native desktop client."""

from __future__ import annotations

from datetime import date as Date
import math
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from services import finance_queries as finance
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


class ForecastResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_eur: float | None = None
    lower_eur: float | None = None
    upper_eur: float | None = None
    fallback: bool
    history_months: int = Field(ge=0)
    selected_model: str = Field(max_length=32)
    selection_reason: str = Field(max_length=240)


class AnomalyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date | None = None
    description: str = Field(default="", max_length=240)
    category: str = Field(default="", max_length=80)
    amount_eur: float
    anomaly_score: float
    severity: str = Field(max_length=16)
    reasons: list[str] = Field(max_length=5)


class InsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: PeriodResponse
    trend: TrendResponse
    top_categories: list[CategoryInsight] = Field(max_length=10)
    unusual_expenses: list[ExpenseInsight] = Field(max_length=10)
    forecast: ForecastResponse
    anomalies: list[AnomalyResponse] = Field(max_length=10)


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


def register_insights_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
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
        )

    api.include_router(router)
