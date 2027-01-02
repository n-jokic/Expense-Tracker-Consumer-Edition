"""Portfolio reads and actions for the desktop Wealth page (NJO-14).

Thin handlers, like plan_actions.py, which also registers the error handler
for ``PlanCommandError``."""

from __future__ import annotations

from datetime import date as _iso_date
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_responses
from domain.money import MAX_SAVINGS_TARGET
from services import portfolio_actions as actions
from .activity_mutations import MutationResponse
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _READ_ERRORS,
                           _WRITE_ERRORS, _response)


class BuyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    symbol: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=120)
    quantity: float = Field(gt=0, le=1_000_000_000)
    total: float = Field(gt=0, le=MAX_SAVINGS_TARGET)
    currency: str = Field(min_length=1, max_length=12)
    trade_date: _iso_date


class SellInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    quantity: float = Field(gt=0)
    price: float = Field(gt=0)
    sell_date: _iso_date
    withheld_tax_eur: float = Field(default=0, ge=0)


class ImportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=10_000_000)
    format: Literal["generic", "ibkr"]
    account_ref: str = Field(default="", max_length=120)


# Read models have no length limits: a long legacy or imported value must not
# fail the whole list.
class Lot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: _iso_date | None
    quantity: float
    cost_eur: float
    rate: float


class PortfolioHolding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    symbol: str
    name: str
    quantity: float
    currency: str
    cost_eur: float
    last_price: float
    last_price_date: _iso_date | None
    value_eur: float
    no_rate: bool  # no exchange rate for the currency: value_eur is the cost
    latest_rate: float | None  # None with no_rate
    lots: list[Lot]
    revision: str


class Trade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    date: _iso_date
    side: str
    symbol: str
    quantity: float
    price: float
    currency: str
    fees_eur: float
    tax_eur: float
    net_cash_eur: float
    basis_eur: float
    broker: str
    external_id: str | None


class DayValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: _iso_date
    value_eur: float


class PortfolioResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    holdings: list[PortfolioHolding]
    trades: list[Trade]
    value_history: list[DayValue]
    history_estimated: bool


class AcceptedRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int
    date: _iso_date
    side: str
    symbol: str
    quantity: float
    price: float
    currency: str
    fees: float
    tax: float
    fx_rate: float


class RowIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int
    issue: str


class ImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted: list[AcceptedRow]
    rejected: list[RowIssue]
    unsupported: list[RowIssue]
    duplicates: int
    cash_change_eur: float


def register_portfolio_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/portfolio", tags=["portfolio"])

    @router.get("", response_model=PortfolioResponse, responses=_READ_ERRORS)
    def portfolio(user: dict[str, Any] = Depends(current_user)):
        return actions.portfolio(int(user["user_id"]))

    @router.post("/buys", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def buy(body: BuyInput, idempotency_key: str | None = _KEY,
            user: dict[str, Any] = Depends(require_csrf)):
        return _response(actions.buy(
            int(user["user_id"]), body.model_dump(),
            idempotency_key=idempotency_key))

    @router.post("/holdings/{holding_id}/sell", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def sell(holding_id: str, body: SellInput, confirmed: bool = False,
             if_match: str | None = _IF_MATCH,
             idempotency_key: str | None = _KEY,
             user: dict[str, Any] = Depends(require_csrf)):
        return _response(actions.sell(
            int(user["user_id"]), holding_id, body.model_dump(),
            confirmed=confirmed, if_match=if_match, idempotency_key=idempotency_key))

    @router.delete("/holdings/{holding_id}", response_model=MutationResponse,
                   responses=_WRITE_ERRORS)
    def remove(holding_id: str, if_match: str | None = _IF_MATCH,
               idempotency_key: str | None = _KEY,
               user: dict[str, Any] = Depends(require_csrf)):
        return _response(actions.remove(
            int(user["user_id"]), holding_id, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/prices/refresh", response_model=MutationResponse,
                 responses={**_CREATE_ERRORS, **error_responses(503)})
    def refresh_prices(idempotency_key: str | None = _KEY,
                       user: dict[str, Any] = Depends(require_csrf)):
        return _response(actions.refresh_prices(
            int(user["user_id"]), idempotency_key=idempotency_key))

    @router.post("/import/preview", response_model=ImportPreview,
                 responses=_CREATE_ERRORS)
    def preview_import(body: ImportInput,
                       user: dict[str, Any] = Depends(require_csrf)):
        return actions.preview_import(body.content, body.format,
                                      body.account_ref)

    @router.post("/import", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def commit_import(body: ImportInput, idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(actions.commit_import(
            int(user["user_id"]), body.content, body.format, body.account_ref,
            idempotency_key=idempotency_key))

    api.include_router(router)
