"""Pydantic contracts for the desktop web API."""

from datetime import datetime

from typing import Annotated

from fastapi import Path
from pydantic import BaseModel, ConfigDict, Field

# The error envelope lives in the domain layer so the desktop API and the sync
# api.py share one contract (drift-guarded by tests/test_error_envelope.py).
from domain.errors import APIError, ErrorResponse

__all__ = [
    "APIError", "ErrorResponse", "User", "HouseholdMember", "Household",
    "MeResponse", "SessionResponse", "StartupExchangeRequest", "LoginRequest",
    "LoginResponse", "RegisterRequest", "RegisterResponse", "HealthResponse", "Taxonomy", "BootstrapSettings",
    "BootstrapResponse",
]


# SQLite cannot look up a larger number.
RowId = Annotated[int, Path(ge=0, le=2**63 - 1)]


class User(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    username: str
    email: str
    display_name: str
    household_id: int | None = None


class HouseholdMember(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    display_name: str


class Household(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    members: list[HouseholdMember] = Field(default_factory=list)


class MeResponse(User):
    model_config = ConfigDict(extra="forbid")

    household: Household | None = None


class SessionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authenticated: bool
    user: MeResponse | None = None
    csrf_token: str | None = None
    setup_complete: bool | None = None  # None without a user
    registration_enabled: bool


class StartupExchangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret: str = Field(min_length=1, max_length=256)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: MeResponse
    csrf_token: str
    setup_complete: bool


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(max_length=128)
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    display_name: str = Field(default="", max_length=160)


class RegisterResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    created: bool


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str


class Taxonomy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[str]
    subcategories: dict[str, list[str]]


class BootstrapSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_currency: str | None = None
    monthly_budget: float | None = None
    fun_money: float | None = None
    fun_categories: list[str] | None = None
    travel_budget: float | None = None
    travel_categories: list[str] | None = None
    salary_day: int | None = None
    bill_reminder_days: int | None = None
    agent_confirm_threshold_eur: float | None = None


class BootstrapResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int
    revision: int
    settings: BootstrapSettings
    rates: dict[str, float]
    taxonomy: Taxonomy
    server_time: datetime
