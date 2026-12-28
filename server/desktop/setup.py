"""First setup for the desktop client (NJO-49), legacy onboarding.py.

Thin handlers over services/setup_commands.py. The setup is offered, not
enforced: the other routes work before it is finished.
"""

from __future__ import annotations

from datetime import date as _iso_date
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from services import setup_commands
from .activity_mutations import MutationResponse
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _READ_ERRORS,
                           _WRITE_ERRORS, _response)

_Text = Annotated[str, Field(max_length=200)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PreferencesInput(_Body):
    default_currency: str = Field(min_length=1, max_length=12)
    rate: float | None = Field(default=None, gt=0)
    monthly_budget: float = Field(ge=0)


class Preferences(_Body):
    default_currency: str
    monthly_budget: float
    rates: dict[str, float]
    revision: str


# The rows have only types here. The service checks the values, and its
# messages name the row.
class OpeningGoal(_Body):
    name: _Text = ""
    liquid_balance_eur: float = 0
    target_eur: float = 0
    interest_rate_pct: float = 0


class OpeningTerm(_Body):
    goal_name: _Text = ""
    name: _Text = ""
    amount_eur: float | None = None
    annual_rate_pct: float = 0
    start_date: _iso_date | None = None
    maturity_date: _iso_date | None = None


class OpeningLoan(_Body):
    name: _Text = ""
    outstanding_eur: float | None = None
    annual_rate_pct: float = 0
    remaining_months: float | None = None
    payment_day: float = 1


class OpeningHolding(_Body):
    symbol: _Text = ""
    name: _Text = ""
    quantity: float | None = None
    cost_eur: float = 0
    current_value_eur: float = 0


class OpeningInput(_Body):
    as_of: _iso_date
    unallocated_cash_eur: float = 0
    savings_goals: list[OpeningGoal] = Field(default=[], max_length=200)
    term_deposits: list[OpeningTerm] = Field(default=[], max_length=200)
    loans: list[OpeningLoan] = Field(default=[], max_length=200)
    holdings: list[OpeningHolding] = Field(default=[], max_length=200)


class OpeningPreview(_Body):
    existing_unallocated_eur: float
    unallocated_cash_eur: float
    resulting_unallocated_eur: float
    opening_adjustment_eur: float
    liquid_savings_eur: float
    term_deposits_eur: float
    loan_principal_eur: float
    holding_cost_eur: float


def register_setup_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/setup", tags=["setup"])

    @router.get("/preferences", response_model=Preferences,
                responses=_READ_ERRORS)
    def preferences(user: dict[str, Any] = Depends(current_user)):
        return setup_commands.preferences(int(user["user_id"]))

    @router.post("/preferences", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_preferences(body: PreferencesInput,
                         if_match: str | None = _IF_MATCH,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(setup_commands.save_preferences(
            int(user["user_id"]), body.default_currency, body.rate,
            body.monthly_budget, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/opening/preview", response_model=OpeningPreview,
                 responses=_CREATE_ERRORS)
    def preview(body: OpeningInput,
                user: dict[str, Any] = Depends(require_csrf)):
        return setup_commands.preview_opening(
            int(user["user_id"]), body.model_dump(mode="json"))

    @router.post("/opening", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def finish(body: OpeningInput, idempotency_key: str | None = _KEY,
               user: dict[str, Any] = Depends(require_csrf)):
        return _response(setup_commands.finish(
            int(user["user_id"]), body.model_dump(mode="json"),
            idempotency_key=idempotency_key))

    api.include_router(router)
