"""Read-only Travel data for the native desktop client."""

from __future__ import annotations

from datetime import date, datetime
import math
from typing import Any, Callable, Literal

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}


class TravelTrip(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=120)
    destination: str = Field(default="", max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    envelope_eur: float
    envelope_amount: float | None = None
    envelope_currency: str = Field(default="EUR", max_length=12)
    dest_currency: str = Field(default="EUR", max_length=12)
    spent_eur: float
    remaining_eur: float
    status: Literal["ACTIVE", "UPCOMING", "PAST"]
    revision: int = Field(ge=0)
    latitude: float | None = None
    longitude: float | None = None
    geocoded_at: datetime | None = None
    checklist_done: int = Field(ge=0)
    checklist_total: int = Field(ge=0)


class TravelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date
    trips: list[TravelTrip] = Field(max_length=100)
    total_envelope_eur: float
    total_spent_eur: float


def _as_date(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return value.date() if hasattr(value, "date") else value


def _as_datetime(value: Any) -> datetime | None:
    if value is None or pd.isna(value):
        return None
    return value.to_pydatetime() if hasattr(value, "to_pydatetime") else value


def _number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _optional_number(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    return _number(value)


def _currency(value: Any) -> str:
    """NULL/NaN-safe currency fallback (same idiom as audit_log._text):
    NULL envelope_currency — what the legacy Streamlit new-trip dialog
    writes — would stringify as "nan" because NaN is truthy, so guard it
    first; the envelope is EUR-denominated there, hence the fallback."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return "EUR"
    return str(value)


def _status(start: date | None, end: date | None, as_of: date) -> Literal["ACTIVE", "UPCOMING", "PAST"]:
    if end is not None and end < as_of:
        return "PAST"
    if start is not None and start > as_of:
        return "UPCOMING"
    return "ACTIVE"


def _checklist_counts(value: Any) -> tuple[int, int]:
    items = value if isinstance(value, list) else []
    valid = [item for item in items if isinstance(item, dict)]
    return sum(bool(item.get("done")) for item in valid), len(valid)


def _spend_by_trip(expenses: pd.DataFrame) -> dict[str, float]:
    if expenses is None or expenses.empty or "trip_id" not in expenses.columns:
        return {}
    linked = expenses[expenses["trip_id"].notna()].copy()
    if linked.empty:
        return {}
    linked["trip_id"] = linked["trip_id"].astype(str)
    linked["amount_eur"] = pd.to_numeric(linked["amount_eur"], errors="coerce").fillna(0.0)
    return {str(trip_id): _number(amount)
            for trip_id, amount in linked.groupby("trip_id")["amount_eur"].sum().items()}


def register_travel_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/travel", response_model=TravelResponse, responses=_ERROR_RESPONSES)
    def travel(
        as_of: date | None = Query(None),
        limit: int = Query(50, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> TravelResponse:
        uid = int(user["user_id"])
        selected_date = as_of or date.today()
        trips = db.get_trips(uid)
        expenses = db.get_expenses(uid)
        spend = _spend_by_trip(expenses)
        # Legacy parity (app_pages/travel.py): the Streamlit page renders
        # every trip (`trips.iterrows()`, no cap), so headline totals are
        # computed over ALL trips; `limit` only pages the returned rows.
        all_trips: list[TravelTrip] = []
        if trips is not None and not trips.empty:
            for _, row in trips.iterrows():
                trip_id = str(row.get("id") or "")
                start = _as_date(row.get("start_date"))
                end = _as_date(row.get("end_date"))
                spent = _number(spend.get(trip_id))
                envelope = _number(row.get("envelope_eur"))
                done, total = _checklist_counts(row.get("checklist_json"))
                all_trips.append(TravelTrip(
                    id=trip_id,
                    name=str(row.get("name") or ""),
                    destination=str(row.get("destination") or ""),
                    start_date=start,
                    end_date=end,
                    envelope_eur=envelope,
                    envelope_amount=_optional_number(row.get("envelope_amount")),
                    envelope_currency=_currency(row.get("envelope_currency")),
                    dest_currency=str(row.get("dest_currency") or "EUR"),
                    spent_eur=spent,
                    remaining_eur=round(envelope - spent, 2),
                    status=_status(start, end, selected_date),
                    revision=max(int(row.get("revision") or 0), 0),
                    latitude=_optional_number(row.get("latitude")),
                    longitude=_optional_number(row.get("longitude")),
                    geocoded_at=_as_datetime(row.get("geocoded_at")),
                    checklist_done=done,
                    checklist_total=total,
                ))
        result = all_trips[:limit]
        return TravelResponse(
            as_of=selected_date,
            trips=result,
            total_envelope_eur=round(sum(item.envelope_eur for item in all_trips), 2),
            total_spent_eur=round(sum(item.spent_eur for item in all_trips), 2),
        )

    api.include_router(router)
