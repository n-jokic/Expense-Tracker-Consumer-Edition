"""Read-only Wealth summary for the native desktop client."""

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

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}


class HoldingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    symbol: str = Field(max_length=32)
    name: str = Field(default="", max_length=120)
    quantity: float
    currency: str = Field(max_length=12)
    cost_eur: float
    last_price: float
    last_price_date: Date | None = None


class TermAccountItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    goal_name: str = Field(max_length=120)
    name: str = Field(default="", max_length=120)
    amount_eur: float
    currency: str = Field(max_length=12)
    annual_rate: float
    start_date: Date | None = None
    maturity_date: Date | None = None
    status: str = Field(max_length=24)


class WealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: Date
    net_worth_eur: float
    savings_eur: float
    locked_eur: float
    portfolio_eur: float
    debt_eur: float
    holdings: list[HoldingItem] = Field(max_length=100)
    term_accounts: list[TermAccountItem] = Field(max_length=100)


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


def register_wealth_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/wealth", response_model=WealthResponse, responses=_ERROR_RESPONSES)
    def wealth(
        as_of: Date | None = Query(None),
        limit: int = Query(50, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> WealthResponse:
        uid = int(user["user_id"])
        selected = as_of or Date.today()
        net_worth = finance.get_net_worth(uid, selected)
        holdings = db.get_holdings(uid)
        terms = db.get_savings_accounts(uid)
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
            )
            for _, row in holdings.head(limit).iterrows()
        ]
        term_rows = [] if terms is None or terms.empty else [
            TermAccountItem(
                id=str(row.get("id") or ""),
                goal_name=str(row.get("goal_name") or ""),
                name=str(row.get("name") or ""),
                amount_eur=_number(row.get("amount_eur")),
                currency=str(row.get("currency") or "EUR"),
                annual_rate=_number(row.get("annual_rate")),
                start_date=_date(row.get("start_date")),
                maturity_date=_date(row.get("maturity_date")),
                status=str(row.get("status") or ""),
            )
            for _, row in terms.head(limit).iterrows()
        ]
        return WealthResponse(
            as_of=selected,
            net_worth_eur=_number(net_worth.get("net_worth_eur")),
            savings_eur=_number(net_worth.get("savings_eur")),
            locked_eur=_number(net_worth.get("locked_eur")),
            portfolio_eur=_number(net_worth.get("portfolio_eur")),
            debt_eur=_number(net_worth.get("debt_eur")),
            holdings=holding_rows,
            term_accounts=term_rows,
        )

    api.include_router(router)
