"""GET /api/web/v1/travel — read-only desktop Travel envelopes.

Wave-6 characterization regeneration: the original tests/test_desktop_travel.py
was destroyed on 2026-09-07; this file re-pins the CURRENT actual behavior of
the existing surface (probed live first — every literal below was read off a
running response before being written down).

Bare-app FastAPI tests mirroring tests/test_desktop_insights.py: the travel
route module is registered on a stub app with a stub principal and the same
envelope wiring as server/desktop.app.create_app, so the error codes asserted
here are the ones the real desktop app emits.

The route (server/desktop/travel.py) is a thin read-only reader over
db.get_trips + db.get_expenses: trips are the #14 vacation entities (legacy
parity reference app_pages/travel.py), and per-trip spend is the sum of
amount_eur over that user's non-deleted expenses whose trip_id points at the
trip. Seeding goes through the owning delegates (db.add_trip /
db.add_expense with trip_id), exactly as tests/test_sync_v4.py seeds — there
is no services-level trip command on this surface. These tests pin:

- empty state = zeroed totals + [] trips, closed key sets on both levels;
- oldest-start-first ordering with undated (NULL start_date) trips LAST;
- spend aggregation counts ONLY trip-linked, non-deleted expenses;
- remaining_eur = round(envelope - spent, 2) (can go negative);
- totals are HEADLINE numbers over ALL of the user's trips regardless of
  limit (legacy parity: app_pages/travel.py renders every trip —
  `trips.iterrows()`, no cap); limit caps only the returned rows;
- status is derived from the as_of QUERY param (not the wall clock):
  end < as_of -> PAST, start > as_of -> UPCOMING, else ACTIVE; undated
  trips are ACTIVE for every as_of;
- checklist_done/total count only dict items of checklist_json;
- limit/as_of 422 envelopes, 405 for every write method, 401 on the real app;
- a trip stored with a NULL envelope_currency (what the legacy Streamlit
  dialog creates) renders as "EUR": the reader null-guards pandas NaN
  (the audit_log._text idiom) before the "EUR" fallback, because the
  envelope is EUR-denominated in the legacy dialog.
"""

from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

import db
from auth import hash_password
from domain.errors import http_error, unexpected_error, validation_error
from server.desktop.travel import TravelResponse, register_travel_routes

_TRAVEL = "/api/web/v1/travel"
_TRIP_KEYS = {"id", "name", "destination", "start_date", "end_date",
              "envelope_eur", "envelope_amount", "envelope_currency",
              "dest_currency", "spent_eur", "remaining_eur", "status",
              "revision", "latitude", "longitude", "geocoded_at",
              "checklist_done", "checklist_total"}


@pytest.fixture()
def users():
    db.init_db()
    ids = [
        db.create_user(f"travel_api_{i}", f"travel_api_{i}@example.test",
                       hash_password("test1234"), f"Travel API {i}")
        for i in (1, 2)
    ]
    try:
        yield ids
    finally:
        for user_id in ids:
            db.delete_user_account(user_id)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    # Same envelope wiring as server/desktop/app.create_app so error codes
    # asserted here are the ones the real desktop app emits.
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, unexpected_error)
    register_travel_routes(app, lambda: {"user_id": user_id})
    return TestClient(app)


def _trip(uid, name, *, start=None, end=None, envelope=0.0, **extra):
    row = {"name": name, "destination": extra.pop("destination", ""),
           "start_date": start, "end_date": end,
           "envelope_eur": envelope, "dest_currency": "EUR"}
    row.update(extra)
    return db.add_trip(uid, row)


def _expense(uid, d, category, amount, description="x", trip_id=None):
    db.add_expense(uid, {"date": d, "category": category,
                         "description": description, "amount": amount,
                         "currency": "EUR", "amount_eur": amount,
                         "trip_id": trip_id})


def _seed_portfolio(uid):
    """Three probe-verified trips: past / active / upcoming (+ an unlinked
    expense). Returns (rome_id, lisbon_id, tokyo_id)."""
    today = date.today()
    rome = _trip(uid, "Rome", destination="Rome, Italy",
                 start=today - timedelta(days=30),
                 end=today - timedelta(days=20), envelope=500.0,
                 participants_json=["Ann"],
                 checklist_json=[{"text": "passport", "done": True},
                                 {"text": "camera", "done": False}])
    lisbon = _trip(uid, "Lisbon", destination="Lisbon",
                   start=today - timedelta(days=5),
                   end=today + timedelta(days=5), envelope=1000.0,
                   checklist_json=["not a dict",
                                   {"text": "map", "done": True}])
    tokyo = _trip(uid, "Tokyo", start=today + timedelta(days=60),
                  end=today + timedelta(days=74), envelope=2000.555,
                  envelope_amount=2300.0, envelope_currency="USD",
                  dest_currency="JPY", latitude=35.6762, longitude=139.6503,
                  geocoded_at=datetime(2026, 1, 15, 10, 30, 0))
    _expense(uid, today - timedelta(days=25), "Travel", 220.25,
             "flight to Rome", trip_id=rome)
    _expense(uid, today - timedelta(days=24), "Food", 79.80, "dinner",
             trip_id=rome)
    _expense(uid, today - timedelta(days=1), "Travel", 2.10, "tram",
             trip_id=lisbon)
    _expense(uid, today, "Coffee", 3.50, "flat white")     # no trip
    return rome, lisbon, tokyo


# ── Clean typed state & response shape ───────────────────────────────────────

def test_travel_empty_user_is_a_clean_typed_state(users):
    with _client(users[0]) as client:
        response = client.get(_TRAVEL, params={"as_of": "2099-01-01"})

    assert response.status_code == 200
    assert response.json() == {"as_of": "2099-01-01", "trips": [],
                               "total_envelope_eur": 0.0,
                               "total_spent_eur": 0.0}


def test_travel_default_as_of_is_today(users):
    with _client(users[0]) as client:
        body = client.get(_TRAVEL).json()

    assert body["as_of"] == date.today().isoformat()
    assert body["trips"] == []


def test_travel_response_and_trip_key_sets_are_exact(users):
    _seed_portfolio(users[0])
    with _client(users[0]) as client:
        body = client.get(_TRAVEL).json()

    assert set(body) == {"as_of", "trips", "total_envelope_eur",
                         "total_spent_eur"}
    assert len(body["trips"]) == 3
    for trip in body["trips"]:
        assert set(trip) == _TRIP_KEYS


# ── Ordering: oldest start first, undated last ───────────────────────────────

def test_travel_trips_ordered_oldest_start_first_undated_last(users):
    uid = users[0]
    today = date.today()
    # Insertion order (undated first!) is deliberately NOT the wire order.
    someday = _trip(uid, "Someday", envelope=100.0)
    tokyo = _trip(uid, "Tokyo", start=today + timedelta(days=60),
                  end=today + timedelta(days=74), envelope=1.0)
    rome = _trip(uid, "Rome", start=today - timedelta(days=30),
                 end=today - timedelta(days=20), envelope=1.0)

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    assert [(t["name"], t["id"]) for t in body["trips"]] == [
        ("Rome", rome), ("Tokyo", tokyo), ("Someday", someday)]
    # The undated trip carries NULL dates through to the wire untouched.
    assert body["trips"][2]["start_date"] is None
    assert body["trips"][2]["end_date"] is None


# ── Aggregation math: per-trip spend + totals ────────────────────────────────

def test_travel_trip_spend_aggregation_math(users):
    uid = users[0]
    _seed_portfolio(uid)

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    by_name = {t["name"]: t for t in body["trips"]}
    # Rome: 220.25 + 79.80 linked expenses (pandas-compensated sum).
    assert by_name["Rome"]["spent_eur"] == 300.05
    # Lisbon: only the linked tram ticket.
    assert by_name["Lisbon"]["spent_eur"] == 2.10
    # Tokyo: no linked expenses at all.
    assert by_name["Tokyo"]["spent_eur"] == 0.0
    # The unlinked flat white is counted nowhere.
    assert body["total_spent_eur"] == 302.15
    assert body["total_envelope_eur"] == 3500.56   # 500 + 1000 + round(2000.555)


def test_travel_remaining_eur_rounds_and_goes_negative_over_envelope(users):
    uid = users[0]
    _seed_portfolio(uid)
    today = date.today()
    sprinter = _trip(uid, "Sprinter", start=today - timedelta(days=3),
                     end=today + timedelta(days=3), envelope=10.0)
    _expense(uid, today - timedelta(days=2), "Travel", 25.0, "sprint",
             trip_id=sprinter)

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    by_name = {t["name"]: t for t in body["trips"]}
    # remaining = round(envelope - spent, 2); fractional envelope rounds UP.
    assert by_name["Rome"]["remaining_eur"] == 199.95
    assert by_name["Tokyo"]["remaining_eur"] == 2000.56
    assert by_name["Sprinter"]["remaining_eur"] == -15.0   # over envelope


# ── Status matrix: derived from the as_of query param ────────────────────────

def test_travel_status_matrix_tracks_as_of(users):
    uid = users[0]
    _seed_portfolio(uid)
    today = date.today()

    def statuses(client, as_of):
        body = client.get(_TRAVEL, params={"as_of": as_of.isoformat()}).json()
        assert body["as_of"] == as_of.isoformat()
        return {t["name"]: t["status"] for t in body["trips"]}

    with _client(uid) as client:
        assert statuses(client, today) == {
            "Rome": "PAST", "Lisbon": "ACTIVE", "Tokyo": "UPCOMING"}
        # Far future: every dated trip is over; undated stays ACTIVE.
        assert statuses(client, today + timedelta(days=200)) == {
            "Rome": "PAST", "Lisbon": "PAST", "Tokyo": "PAST"}
        # Far past: every dated trip has not started yet.
        assert statuses(client, today - timedelta(days=200)) == {
            "Rome": "UPCOMING", "Lisbon": "UPCOMING", "Tokyo": "UPCOMING"}
        # Boundary days are INCLUSIVE on both edges: end == as_of is not yet
        # PAST, start == as_of is not UPCOMING — both land on ACTIVE.
        assert statuses(client, today - timedelta(days=20))["Rome"] == "ACTIVE"
        assert statuses(client, today + timedelta(days=60))["Tokyo"] == "ACTIVE"


# ── Checklist counts ─────────────────────────────────────────────────────────

def test_travel_checklist_counts_only_dict_items(users):
    uid = users[0]
    _seed_portfolio(uid)

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    by_name = {t["name"]: t for t in body["trips"]}
    assert (by_name["Rome"]["checklist_done"],
            by_name["Rome"]["checklist_total"]) == (1, 2)
    # The bare "not a dict" entry is filtered out of both counters.
    assert (by_name["Lisbon"]["checklist_done"],
            by_name["Lisbon"]["checklist_total"]) == (1, 1)
    assert (by_name["Tokyo"]["checklist_done"],
            by_name["Tokyo"]["checklist_total"]) == (0, 0)


# ── Optional-field passthrough + revision ────────────────────────────────────

def test_travel_optional_fields_and_revision_round_trip(users):
    uid = users[0]
    rome, _, _ = _seed_portfolio(uid)
    db.update_trip(uid, rome, {"name": "Rome v2"})

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    by_name = {t["name"]: t for t in body["trips"]}
    assert "Rome v2" in by_name
    assert by_name["Rome v2"]["revision"] == 2          # add_trip -> 1, +1
    assert by_name["Lisbon"]["revision"] == 1
    tokyo = by_name["Tokyo"]
    assert tokyo["envelope_eur"] == 2000.555
    assert tokyo["envelope_amount"] == 2300.0
    assert tokyo["envelope_currency"] == "USD"
    assert tokyo["dest_currency"] == "JPY"
    assert tokyo["latitude"] == 35.6762
    assert tokyo["longitude"] == 139.6503
    assert tokyo["geocoded_at"] == "2026-01-15T10:30:00"
    # NULL envelope_currency — what the legacy Streamlit dialog writes
    # (app_pages/travel.py new-trip form never passes the key; db.add_trip
    # stores None) — falls back to "EUR": the envelope is EUR-denominated
    # there, and the reader null-guards pandas NaN before the fallback.
    assert by_name["Rome v2"]["envelope_currency"] == "EUR"
    assert by_name["Rome v2"]["envelope_amount"] is None


# ── limit caps ONLY the returned rows, never the totals ──────────────────────

def test_travel_limit_caps_rows_not_totals(users):
    uid = users[0]
    _seed_portfolio(uid)                                # Rome < Lisbon < Tokyo

    with _client(uid) as client:
        one = client.get(_TRAVEL, params={"limit": 1}).json()
        two = client.get(_TRAVEL, params={"limit": 2}).json()
        default = client.get(_TRAVEL).json()

    assert [t["name"] for t in one["trips"]] == ["Rome"]
    # Headline totals cover ALL the user's trips (legacy parity:
    # app_pages/travel.py renders `trips.iterrows()` with no cap) —
    # 500 + 1000 + round(2000.555) envelope, 300.05 + 2.10 spent.
    assert one["total_envelope_eur"] == 3500.56
    assert one["total_spent_eur"] == 302.15
    assert [t["name"] for t in two["trips"]] == ["Rome", "Lisbon"]
    assert two["total_envelope_eur"] == 3500.56
    assert two["total_spent_eur"] == 302.15
    assert len(default["trips"]) == 3                   # default limit is 50


def test_travel_limit_validation_uses_project_envelope(users):
    with _client(users[0]) as client:
        for bad in (0, -1, 101, 1000):
            response = client.get(_TRAVEL, params={"limit": bad})
            assert response.status_code == 422, bad
            body = response.json()
            assert body["error"]["code"] == "VALIDATION_ERROR", bad
            assert body["error"]["message"] == "Request validation failed"
            assert body["error"]["details"][0]["loc"] == ["query", "limit"]
        for boundary in (1, 50, 100):
            assert client.get(_TRAVEL,
                              params={"limit": boundary}).status_code == 200


def test_travel_as_of_validation_uses_project_envelope(users):
    with _client(users[0]) as client:
        for bad in ("bogus", "2026-13-01", "2026-02-30", "2026-10"):
            response = client.get(_TRAVEL, params={"as_of": bad})
            assert response.status_code == 422, bad
            body = response.json()
            assert body["error"]["code"] == "VALIDATION_ERROR", bad
            assert body["error"]["message"] == "Request validation failed"
            assert body["error"]["details"][0]["loc"] == ["query", "as_of"]


# ── Read-only surface: every write method is a 405 envelope ──────────────────

def test_travel_is_read_only_over_http(users):
    with _client(users[0]) as client:
        for method, kwargs in (("post", {"json": {}}), ("put", {"json": {}}),
                               ("patch", {"json": {}}), ("delete", {})):
            response = getattr(client, method)(_TRAVEL, **kwargs)
            assert response.status_code == 405, method
            assert response.json() == {
                "error": {"code": "METHOD_NOT_ALLOWED",
                          "message": "Method not allowed", "details": None}}, method


# ── Deletion semantics + user isolation ──────────────────────────────────────

def test_travel_soft_deleted_trip_disappears(users):
    uid = users[0]
    rome, lisbon, tokyo = _seed_portfolio(uid)
    assert db.delete_trip(uid, rome) is True

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    assert [t["name"] for t in body["trips"]] == ["Lisbon", "Tokyo"]
    assert body["total_envelope_eur"] == 3000.56        # Rome's 500 dropped


def test_travel_soft_deleted_expense_stops_counting(users):
    uid = users[0]
    rome, _, _ = _seed_portfolio(uid)
    expenses = db.get_expenses(uid)
    dinner_id = str(expenses.loc[expenses["description"] == "dinner"]
                    .iloc[0]["id"])

    assert db.soft_delete_expense(uid, dinner_id) is True

    with _client(uid) as client:
        body = client.get(_TRAVEL).json()

    rome_row = next(t for t in body["trips"] if t["name"] == "Rome")
    assert rome_row["spent_eur"] == 220.25              # only the flight left
    assert rome_row["remaining_eur"] == 279.75
    assert body["total_spent_eur"] == 222.35


def test_travel_is_scoped_to_the_requesting_user(users):
    first, second = users
    today = date.today()
    _seed_portfolio(first)
    secret = _trip(second, "Secret", start=today - timedelta(days=1),
                   end=today + timedelta(days=1), envelope=999.0)
    _expense(second, today, "Travel", 50.0, "secret spend", trip_id=secret)

    with _client(first) as client:
        mine = client.get(_TRAVEL).json()
    with _client(second) as client:
        theirs = client.get(_TRAVEL).json()

    assert [t["name"] for t in mine["trips"]] == ["Rome", "Lisbon", "Tokyo"]
    assert all(t["name"] != "Secret" for t in mine["trips"])
    assert mine["total_envelope_eur"] == 3500.56
    assert mine["total_spent_eur"] == 302.15
    assert [t["name"] for t in theirs["trips"]] == ["Secret"]
    assert theirs["total_envelope_eur"] == 999.0
    assert theirs["total_spent_eur"] == 50.0


# ── Auth + response model ────────────────────────────────────────────────────

def test_travel_requires_authentication():
    # Mirrors tests/test_desktop_api.py auth controls: the REAL desktop app
    # must answer an anonymous /travel with the exact 401 envelope.
    from server.desktop.app import app

    with TestClient(app) as client:
        response = client.get(_TRAVEL)

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "UNAUTHENTICATED",
                                         "message": "Authentication required",
                                         "details": None}}


def test_travel_response_model_forbids_unknown_fields(users):
    with _client(users[0]) as client:
        response = client.get(_TRAVEL)

    assert response.status_code == 200
    body = response.json()
    TravelResponse(**body)      # round-trips cleanly

    top_level = dict(body)
    top_level["mystery"] = 1
    with pytest.raises(ValidationError):
        TravelResponse(**top_level)

    if body["trips"]:
        nested = dict(body)
        nested["trips"] = [dict(body["trips"][0], nope=1)]
        with pytest.raises(ValidationError):
            TravelResponse(**nested)
