"""Read-only Wealth summary for the native desktop client.

Term deposits are NOT duplicated here: the canonical term read is
GET /api/web/v1/plan/savings/terms (slice 5E), which carries the legacy
term-card value math (current/maturity values, days left, matured flag).
The Wealth surface serves the net-worth KPIs plus the holdings rows with
their EUR value, so the page shows Value/Gain like the legacy portfolio
table (app_pages/portfolio.py:286-300).
"""

from __future__ import annotations

from datetime import date as Date
import math
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from domain.money import find_rate, get_rates
from services import finance_queries as finance
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}


class HoldingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    # No length limits: an imported symbol can be long, and one long value
    # must not fail the whole page.
    symbol: str
    name: str = ""
    quantity: float
    currency: str
    cost_eur: float
    last_price: float
    last_price_date: Date | None = None
    # quantity * last_price converted to EUR with the SAME rates conversion
    # as finance_queries.get_portfolio_metrics — the legacy portfolio table's
    # Value column (Gain = value_eur - cost_eur is client-side).
    value_eur: float
    no_rate: bool  # no exchange rate for the currency: value_eur is the cost


class WealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: Date
    net_worth_eur: float
    unallocated_eur: float
    savings_eur: float
    locked_eur: float
    portfolio_eur: float
    debt_eur: float
    holdings: list[HoldingItem] = Field(max_length=100)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _date(value: Any) -> Date | None:
    if value is None or pd.isna(value):
        return None
    return value.date() if hasattr(value, "date") else value


def _holding_value_eur(row: Any, rates: dict[str, float]) -> float:
    """quantity * last_price-in-EUR — the legacy portfolio Value column."""
    price = _number(row.get("last_price"))
    rate = find_rate(row.get("currency"), rates)
    # No price yet, or no rate: the cost, as in finance.portfolio_metrics
    if price <= 0 or rate is None:
        return _number(row.get("cost_eur"))
    return _number(row.get("quantity")) * (price / rate)


def register_wealth_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/wealth", response_model=WealthResponse, responses=_ERROR_RESPONSES)
    def wealth(
        limit: int = Query(50, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> WealthResponse:
        uid = int(user["user_id"])
        net_worth = finance.get_net_worth(uid)
        holdings = db.get_holdings(uid)
        # Same conversion as finance_queries.get_portfolio_metrics (643-663):
        # get_rates over the user's settings, last_price / rate for
        # non-EUR rows with a live price.
        rates = get_rates(db.get_settings(uid))
        holding_rows = [] if holdings is None or holdings.empty else [
            HoldingItem(
                id=str(row.get("id") or ""),
                symbol=str(row.get("symbol") or ""),
                name=str(row.get("name") or ""),
                quantity=_number(row.get("quantity")),
                currency=str(row.get("currency") or "EUR"),
                cost_eur=_number(row.get("cost_eur")),
                last_price=_number(row.get("last_price")),
                last_price_date=_date(row.get("last_price_date")),
                value_eur=_holding_value_eur(row, rates),
                no_rate=find_rate(row.get("currency"), rates) is None,
            )
            for _, row in holdings.head(limit).iterrows()
        ]
        return WealthResponse(
            as_of=Date.today(),
            net_worth_eur=_number(net_worth.get("net_worth_eur")),
            unallocated_eur=_number(net_worth.get("unallocated_eur")),
            savings_eur=_number(net_worth.get("savings_eur")),
            locked_eur=_number(net_worth.get("locked_eur")),
            portfolio_eur=_number(net_worth.get("portfolio_eur")),
            debt_eur=_number(net_worth.get("debt_eur")),
            holdings=holding_rows,
        )

    api.include_router(router)
