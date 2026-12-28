"""Travel budget, spending per period, place search and weather for the
desktop Travel page (NJO-45). The numbers follow app_pages/travel.py.

Place search and weather use the services and requests of the legacy page
(services/travel_apis.py): Nominatim gets the search text, and Open-Meteo gets
the coordinates and the dates of one trip. Both only after a click.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from domain.money import MAX_SAVINGS_TARGET
from domain.periods import Period
from services import travel_commands
from services.travel_queries import (prorated_travel_budget, travel_rows,
                                     vacation_balance)
from .activity_mutations import MutationResponse
from .plan_actions import _IF_MATCH, _KEY, _READ_ERRORS, _WRITE_ERRORS, _response


class TravelMonth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str
    spent_eur: float


class TravelOverview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date
    through: date
    years: list[int]
    spent_eur: float
    # The calendar-day share of the yearly budget; 0 without a budget.
    budget_eur: float
    months: list[TravelMonth]
    # None: there is no vacation savings goal.
    vacation_saved_eur: float | None


class TravelBudgetSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_eur: float
    categories: list[str]
    options: list[str]
    revision: str


class TravelBudgetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    budget_eur: float = Field(ge=0, le=MAX_SAVINGS_TARGET)
    categories: list[str] = Field(max_length=2000)


class TravelPlace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    latitude: float
    longitude: float


class TravelWeatherDay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    t_max: float | None
    t_min: float | None
    precip_mm: float | None


def register_travel_overview_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/travel", tags=["travel"])

    @router.get("/overview", response_model=TravelOverview,
                responses=_READ_ERRORS)
    def overview(
        start: Annotated[date, Query(ge=date(1900, 1, 1))],
        through: Annotated[date, Query(le=date(2999, 12, 31))],
        user: dict[str, Any] = Depends(current_user),
    ) -> TravelOverview:
        if through < start:
            raise HTTPException(status_code=422, detail={
                "code": "VALIDATION_ERROR",
                "message": "Through must be on or after From."})
        uid = int(user["user_id"])
        settings = travel_commands.budget_settings(uid)
        period = Period(start, through + timedelta(days=1))
        expenses = db.get_expenses(uid)
        rows = travel_rows(expenses, travel_commands.travel_pairs(
            db.get_settings(uid)), period)
        months = [] if rows.empty else [
            TravelMonth(month=str(month), spent_eur=float(amount))
            for month, amount in rows.groupby(
                rows["date"].dt.to_period("M"))["amount_eur"].sum().items()]
        years = {date.today().year}
        if not expenses.empty:
            years |= {int(year) for year in expenses["date"].dropna().dt.year}
        return TravelOverview(
            start=start, through=through, years=sorted(years, reverse=True),
            spent_eur=sum(item.spent_eur for item in months),
            budget_eur=prorated_travel_budget(settings["budget_eur"], period),
            months=months,
            vacation_saved_eur=vacation_balance(db.get_savings(uid)))

    @router.get("/settings", response_model=TravelBudgetSettings,
                responses=_READ_ERRORS)
    def budget_settings(user: dict[str, Any] = Depends(current_user)):
        return travel_commands.budget_settings(int(user["user_id"]))

    @router.post("/settings", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def save_budget_settings(body: TravelBudgetInput,
                             if_match: str | None = _IF_MATCH,
                             idempotency_key: str | None = _KEY,
                             user: dict[str, Any] = Depends(require_csrf)):
        return _response(travel_commands.save_budget_settings(
            int(user["user_id"]), body.budget_eur, body.categories,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.get("/places", response_model=list[TravelPlace],
                responses=_READ_ERRORS)
    def places(q: Annotated[str, Query(min_length=1, max_length=200)],
               user: dict[str, Any] = Depends(current_user)):
        from services import travel_apis
        hits = travel_apis.geocode_destination(q.strip())
        if not hits:
            # Do not remember a failed request for the next 30 minutes.
            travel_apis.geocode_destination.clear(q.strip())
        return [TravelPlace(name=hit["name"], latitude=hit["lat"],
                            longitude=hit["lon"]) for hit in hits]

    @router.get("/trips/{trip_id}/weather",
                response_model=list[TravelWeatherDay], responses=_READ_ERRORS)
    def weather(trip_id: Annotated[str, Path(min_length=1, max_length=64)],
                user: dict[str, Any] = Depends(current_user)):
        """One row per day; empty when there is no forecast for the dates or
        the service cannot be reached."""
        trips = db.get_trips(int(user["user_id"]))
        trip = trips[trips["id"] == trip_id]
        if trip.empty:
            raise HTTPException(status_code=404, detail={
                "code": "TRIP_NOT_FOUND", "message": "Trip not found."})
        needed = trip.iloc[0][["latitude", "longitude",
                               "start_date", "end_date"]]
        if needed.isna().any():
            raise HTTPException(status_code=422, detail={
                "code": "VALIDATION_ERROR",
                "message": "Choose a location and dates for this trip first."})
        from services import travel_apis
        arguments = (float(needed["latitude"]), float(needed["longitude"]),
                     str(pd.Timestamp(needed["start_date"]).date()),
                     str(pd.Timestamp(needed["end_date"]).date()))
        forecast = travel_apis.destination_forecast(*arguments)
        if not forecast:
            travel_apis.destination_forecast.clear(*arguments)
            return []
        return [TravelWeatherDay(date=day["date"], t_max=day["t_max"],
                                 t_min=day["t_min"], precip_mm=day["precip_mm"])
                for day in forecast["days"]]

    api.include_router(router)
