"""Travel for the native desktop client: the trip envelope reader
plus the Wave-7 legacy trip mutations (create / checklist + destination +
participants update / soft delete with expense unlink).

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key and delegate
to services/travel_commands.py, which owns the ENTIRE durable idempotency
lifecycle (claim-first, replay, release-on-failure) — this module holds no
sessions and no ORM references, mirroring server/desktop/household.py
conventions. Ids travel in paths only; free-text WRITE bodies carry
max_length caps (#46 lesson) while the READ models serve what is stored
(audit_log P3 precedent — sync/legacy rows may exceed the write caps). A GENERIC trip edit (envelope/dates/name after creation)
is deliberately absent — the legacy page has none.

Budget settings, spending per period, place search and weather are in
server/desktop/travel_overview.py.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Annotated, Any, Callable, Literal

import pandas as pd
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from domain.errors import error_responses as _error_responses
from services import travel_commands
from services.travel_queries import trip_expenses, vacation_balance
from utils import trip_days, trip_elapsed_days, trip_pace, trip_per_day
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
# Travel mutations add 400 (IDEMPOTENCY_KEY_INVALID) and 409 (key reuse /
# unknown outcome) to the read set — household precedent.
_TRAVEL_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 428, 500)

# MutationResponse.affected_ids caps the WIRE list at 10; travel commands
# touch at most one id, but the cap stays deterministic for safety.
_MUTATION_IDS_CAP = 10  # == MutationResponse.affected_ids max_length


class TravelChecklistItem(BaseModel):
    """One packing-list row (legacy checkbox parity: the Streamlit expander
    renders checklist_json items with done checkboxes). Non-dict junk in the
    stored list is filtered, mirroring _checklist_counts."""

    model_config = ConfigDict(extra="forbid")

    # No read cap (audit_log P3 precedent: the READ model serves what is
    # stored): legacy Streamlit checklist rows predate the sync STR_MAX=500
    # write cap, and one oversized row must not fail response validation
    # and 500 the whole GET /travel.
    text: str = ""
    done: bool = False


class TravelPacePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    spent_eur: float
    planned_eur: float


class TravelTrip(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    # No read cap on name/destination (audit_log P3 precedent: the READ
    # model serves what is stored): the legacy new-trip dialog's
    # st.text_input is unbounded and sync stores up to STR_MAX=500 (the
    # WRITE models cap at 500 for parity), so capped reads let a longer
    # stored row 500 the whole GET /travel.
    name: str = ""
    destination: str = ""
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
    checklist: list[TravelChecklistItem] = Field(default_factory=list)
    participants: list[str] = Field(default_factory=list)
    # Pacing (utils.trip_*): 0 days when the trip has no dates.
    days: int = 0
    elapsed_days: int = 0
    per_day_eur: float = 0.0
    planned_to_date_eur: float = 0.0
    pace: Literal["fast", "on", "none"] = "none"
    # Total spent after each day against the even plan, from the day before
    # the trip (legacy trip_pace_series).
    pace_series: list[TravelPacePoint] = Field(default_factory=list)
    # Upcoming trips only: what the vacation goal does not cover yet.
    savings_gap_eur: float = 0.0
    savings_per_month_eur: float = 0.0


class TravelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date
    trips: list[TravelTrip] = Field(max_length=100)
    total_envelope_eur: float
    total_spent_eur: float


# ── Wave-7 mutations (household conventions) ─────────────────────────────────

class TravelMutationResponse(MutationResponse):
    """MutationResponse + trip_id: populated for every trip-scoped outcome
    (create returns the new id; update/delete echo the path id)."""

    trip_id: str | None = None


class TravelCreateRequest(BaseModel):
    """The legacy new-trip dialog's fields (app_pages/travel.py): the
    service owns every guard (legacy range guard, currency selectbox set,
    MAX_AMOUNT envelope, sync-worded participants/checklist validators), so
    the transport only caps free-text lengths and rejects non-finite money
    (allow_inf_nan=False) before hashing."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=120)
    destination: str = Field(default="", max_length=500)
    start_date: date | None = None
    end_date: date | None = None
    # No ge/le here ON PURPOSE: the service owns the envelope bounds with
    # the exact sync wording ("envelope_eur must be >= 0 and <= 1000000");
    # allow_inf_nan=False (model config) keeps non-finite money at 422.
    envelope_eur: float = 0.0
    envelope_amount: float | None = None
    envelope_currency: str | None = Field(default=None, min_length=1,
                                          max_length=12)
    dest_currency: str = Field(default="EUR", min_length=1, max_length=12)
    participants: list[str] | None = None
    checklist: list[dict[str, Any]] | None = None


class TravelUpdateRequest(BaseModel):
    """ONLY the keys the legacy page ever sends (checklist_json /
    destination / participants_json); None keys are not written. Item
    shapes stay raw dicts so the service's sync-worded validators own the
    exact rejections."""

    model_config = ConfigDict(extra="forbid")

    checklist: list[dict[str, Any]] | None = None
    destination: str | None = Field(default=None, max_length=500)
    participants: list[str] | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class TravelActionRequest(BaseModel):
    """Empty marker body for the delete action ({}): ids travel in the path
    (5D conventions)."""

    model_config = ConfigDict(extra="forbid")


_TRIP_ID = Annotated[str, Path(min_length=1, max_length=64)]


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


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _checklist_items(value: Any) -> list[dict[str, Any]]:
    """Renderable checklist rows (legacy checkbox parity): non-dict junk is
    filtered, mirroring _checklist_counts; text/done coerce defensively."""
    items = value if isinstance(value, list) else []
    return [{"text": str(item.get("text", "")),
             "done": bool(item.get("done"))}
            for item in items if isinstance(item, dict)]


def _checklist_counts(value: Any) -> tuple[int, int]:
    items = value if isinstance(value, list) else []
    valid = [item for item in items if isinstance(item, dict)]
    return sum(bool(item.get("done")) for item in valid), len(valid)


def register_travel_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so the read-only bare-app tests can keep
    # the two-argument registration; app.py passes the real CSRF guard for
    # the mutating travel routes below (household/plan convention).
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/travel", response_model=TravelResponse,
                responses=_ERROR_RESPONSES)
    def travel(
        as_of: date | None = Query(None),
        limit: int = Query(50, ge=1, le=100),
        user: dict[str, Any] = Depends(current_user),
    ) -> TravelResponse:
        uid = int(user["user_id"])
        selected_date = as_of or date.today()
        trips = db.get_trips(uid)
        expenses = db.get_expenses(uid)
        pairs = travel_commands.travel_pairs(db.get_settings(uid))
        saved = vacation_balance(db.get_savings(uid)) or 0.0
        spend_rows = []
        # Legacy parity (app_pages/travel.py): the Streamlit page renders
        # every trip (`trips.iterrows()`, no cap), so headline totals are
        # computed over ALL trips; `limit` only pages the returned rows.
        all_trips: list[TravelTrip] = []
        if trips is not None and not trips.empty:
            for _, row in trips.iterrows():
                trip_id = str(row.get("id") or "")
                start = _as_date(row.get("start_date"))
                end = _as_date(row.get("end_date"))
                rows = trip_expenses(
                    expenses, pairs, trip_id, start,
                    min(end, selected_date) if end else selected_date)
                spend_rows.append(rows)
                spent = _number(rows["amount_eur"].sum())
                envelope = _number(row.get("envelope_eur"))
                done, total = _checklist_counts(row.get("checklist_json"))
                status = _status(start, end, selected_date)
                pacing: dict[str, Any] = {}
                if start is not None and end is not None:
                    days = trip_days(start, end)
                    elapsed = trip_elapsed_days(start, selected_date, days)
                    per_day = trip_per_day(envelope, days)
                    pacing = {
                        "days": days, "elapsed_days": elapsed,
                        "per_day_eur": per_day,
                        "planned_to_date_eur": per_day * elapsed,
                        "pace": trip_pace(status == "ACTIVE", spent, per_day,
                                          elapsed, envelope)}
                    # A stored trip can have any dates; no chart past 1000 days.
                    if 0 < elapsed <= 1000:
                        spent_on = rows.groupby(
                            pd.to_datetime(rows["date"]))["amount_eur"].sum()
                        pacing["pace_series"] = [
                            {"date": day.date(),
                             "spent_eur": float(spent_on[:day].sum()),
                             "planned_eur": per_day * index}
                            for index, day in enumerate(pd.date_range(
                                start - timedelta(days=1), periods=elapsed + 1))]
                if status == "UPCOMING" and envelope > saved:
                    gap = envelope - saved
                    months = max((start - selected_date).days / 30.4, 0.5)
                    pacing |= {"savings_gap_eur": gap,
                               "savings_per_month_eur": gap / months}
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
                    status=status,
                    revision=max(int(row.get("revision") or 0), 0),
                    latitude=_optional_number(row.get("latitude")),
                    longitude=_optional_number(row.get("longitude")),
                    geocoded_at=_as_datetime(row.get("geocoded_at")),
                    checklist_done=done,
                    checklist_total=total,
                    checklist=_checklist_items(row.get("checklist_json")),
                    participants=[str(name) for name in
                                  _list(row.get("participants_json"))],
                    **pacing,
                ))
        result = all_trips[:limit]
        return TravelResponse(
            as_of=selected_date,
            trips=result,
            total_envelope_eur=round(sum(item.envelope_eur for item in all_trips), 2),
            # One expense can fall inside two overlapping trips.
            total_spent_eur=round(float(
                pd.concat(spend_rows).drop_duplicates("id")["amount_eur"].sum())
                if spend_rows else 0.0, 2),
        )

    # ── Wave-7 mutations ──────────────────────────────────────────────────────
    # Thin handlers: the service owns the ENTIRE idempotency lifecycle
    # (claim-first, default release-on-error, 5E-0b post-commit latch),
    # every durable write AND the data-revision bump (legacy
    # q.bump_db_version parity).

    @router.post("/travel/trips", response_model=TravelMutationResponse,
                 responses=_TRAVEL_MUTATION_ERROR_RESPONSES)
    def create_trip(
        body: TravelCreateRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> TravelMutationResponse:
        try:
            outcome = travel_commands.create_trip(
                int(user["user_id"]), name=body.name,
                destination=body.destination, start_date=body.start_date,
                end_date=body.end_date, envelope_eur=body.envelope_eur,
                envelope_amount=body.envelope_amount,
                envelope_currency=body.envelope_currency,
                dest_currency=body.dest_currency,
                participants=body.participants, checklist=body.checklist,
                idempotency_key=idempotency_key)
        except travel_commands.TravelCommandError as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc
        return TravelMutationResponse(
            changed=bool(outcome.changed), revision=outcome.revision,
            affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
            message=outcome.message, trip_id=outcome.trip_id)

    @router.post("/travel/trips/{trip_id}/update",
                 response_model=TravelMutationResponse,
                 responses=_TRAVEL_MUTATION_ERROR_RESPONSES)
    def update_trip(
        trip_id: _TRIP_ID,
        body: TravelUpdateRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> TravelMutationResponse:
        try:
            outcome = travel_commands.update_trip(
                int(user["user_id"]), trip_id, checklist=body.checklist,
                destination=body.destination,
                participants=body.participants,
                latitude=body.latitude, longitude=body.longitude,
                if_match=if_match, idempotency_key=idempotency_key)
        except travel_commands.TravelCommandError as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc
        return TravelMutationResponse(
            changed=bool(outcome.changed), revision=outcome.revision,
            affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
            message=outcome.message, trip_id=outcome.trip_id)

    @router.post("/travel/trips/{trip_id}/delete",
                 response_model=TravelMutationResponse,
                 responses=_TRAVEL_MUTATION_ERROR_RESPONSES)
    def delete_trip(
        trip_id: _TRIP_ID,
        body: TravelActionRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> TravelMutationResponse:
        try:
            outcome = travel_commands.delete_trip(
                int(user["user_id"]), trip_id, if_match=if_match,
                idempotency_key=idempotency_key)
        except travel_commands.TravelCommandError as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc
        return TravelMutationResponse(
            changed=bool(outcome.changed), revision=outcome.revision,
            affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
            message=outcome.message, trip_id=outcome.trip_id)

    api.include_router(router)
