"""GET /api/web/v1/travel — read-only desktop Travel envelopes.

Wave-6 characterization regeneration: the original tests/test_desktop_travel.py
was destroyed on 2026-09-07; this file re-pins the CURRENT actual behavior of
the existing surface (probed live first — every literal below was read off a
running response before being written down).

Bare-app FastAPI tests mirroring tests/test_desktop_insights.py: the travel
route module is registered on a stub app with a stub principal and the same
envelope wiring as server/desktop.app.create_app, so the error codes asserted
here are the ones the real desktop app emits.

The route module (server/desktop/travel.py) started as a thin read-only
reader over db.get_trips + db.get_expenses: trips are the #14 vacation
entities (legacy parity reference app_pages/travel.py), and per-trip spend
is the sum of amount_eur over that user's non-deleted expenses that belong
to the trip. Seeding goes through the owning delegates (db.add_trip /
db.add_expense with trip_id), exactly as tests/test_sync_v4.py seeds. Wave-7
adds the LEGACY trip mutations on the same module (create / checklist +
destination + participants update / soft delete with expense unlink) via
services/travel_commands.py — the deliberately-absent generic trip edit
(envelope/dates are creation-only in the legacy page) stays absent. These
tests pin:

- empty state = zeroed totals + [] trips, closed key sets on both levels;
- oldest-start-first ordering with undated (NULL start_date) trips LAST;
- spend counts trip-linked expenses plus, as the legacy page does, expenses
  in a travel category inside the trip dates (NJO-45; more cases in
  tests/test_desktop_travel_budget.py);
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
  new-trip dialog writes) renders as "EUR": the reader null-guards pandas NaN
  (the audit_log._text idiom) before the "EUR" fallback, because the
  envelope is EUR-denominated there.

Wave-7 mutation pins (POST /api/web/v1/travel/trips[...], household
conventions: CSRF + optional Idempotency-Key, typed error envelopes):

- create → GET reflects the row; the response carries the data_revision
  bump (the wrapper owns the legacy q.bump_db_version parity bump);
- validation matrix with EXACT messages: the legacy new-trip guard
  "A name and a valid date range are required." (blank name, inverted
  dates), the sync envelope wording "envelope_eur must be >= 0 and <=
  1000000", the settings currency wording, and the sync participant /
  checklist validators' native wording; transport-shape breaks are the
  VALIDATION_ERROR envelope;
- the READ model serves what is stored (the audit_log P3 precedent): a
  stored destination or checklist text LONGER than the write caps — pushed
  by sync or left by legacy Streamlit rows — must render instead of
  failing response validation and 500ing the whole GET /travel read,
  with the delete button on the broken read; WRITES stay capped at the
  sync's STR_MAX=500 (transport 422 VALIDATION_ERROR, loc
  body.destination, on both create and update);
- update (checklist + destination + participants ONLY) and soft delete with
  expense unlink; delegate False → typed 404 TRIP_NOT_FOUND; a keyed delete
  replay replays the 200 while a keyless delete-again is the 404;
- two-user isolation (B cannot update/delete A's trip), audit rows
  (CREATE/UPDATE/DELETE on "trips"), claim-first idempotency (byte-identical
  replays, no duplicate trip, actor-scoped keys, released claims after
  PRE-commit rejections), CSRF 403 and real-app 401s.
"""

from datetime import date, datetime, timedelta
import uuid

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

import db
from auth import hash_password
from domain.errors import http_error, unexpected_error, validation_error
from server.desktop.travel import (TravelMutationResponse, TravelResponse,
                                   register_travel_routes)

_TRAVEL = "/api/web/v1/travel"
_TRIPS = "/api/web/v1/travel/trips"
_TRIP_KEYS = {"id", "name", "destination", "start_date", "end_date",
              "envelope_eur", "envelope_amount", "envelope_currency",
              "dest_currency", "spent_eur", "remaining_eur", "status",
              "revision", "latitude", "longitude", "geocoded_at",
              "checklist_done", "checklist_total", "checklist",
              "participants", "days", "elapsed_days", "per_day_eur",
              "planned_to_date_eur", "pace", "pace_series",
              "savings_gap_eur", "savings_per_month_eur"}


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
    # The bare "not a dict" entry is filtered out of both counters — and out
    # of the renderable checklist rows (legacy checkbox parity, Wave 7).
    assert (by_name["Lisbon"]["checklist_done"],
            by_name["Lisbon"]["checklist_total"]) == (1, 1)
    assert by_name["Lisbon"]["checklist"] == [{"text": "map", "done": True}]
    assert by_name["Rome"]["checklist"] == [
        {"text": "passport", "done": True}, {"text": "camera", "done": False}]
    assert (by_name["Tokyo"]["checklist_done"],
            by_name["Tokyo"]["checklist_total"]) == (0, 0)
    assert by_name["Tokyo"]["checklist"] == []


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


# ══ Wave-7 mutations ══════════════════════════════════════════════════════════
# Household conventions (tests/test_desktop_household.py): stub app + stub
# CSRF dependency; typed envelopes read off response.json()["detail"].

from domain.money import MAX_AMOUNT, SUPPORTED_CURRENCIES  # noqa: E402


def _mutation_client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, unexpected_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    register_travel_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _mpost(client: TestClient, path: str, body=None, key=None, csrf=True,
           revision=None):
    """A trip change sends the stored revision, unless ``revision`` is given."""
    headers: dict[str, str] = {}
    if path.endswith(("/update", "/delete")):
        with db.get_session() as s:
            trip = s.get(db.Trip, path.split("/")[-2])
            headers["If-Match"] = str(trip.revision if trip else 1)
    if revision is not None:
        headers["If-Match"] = revision
    if csrf:
        headers["X-CSRF-Token"] = "t"
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(path, headers=headers,
                       json=body if body is not None else {})


def _create(client: TestClient, body: dict, key=None):
    return _mpost(client, _TRIPS, body, key)


_TRIP_BODY = {"name": "Lisbon", "destination": "Lisbon, Portugal",
              "start_date": "2026-10-01", "end_date": "2026-10-08",
              "envelope_eur": 1000.0, "participants": ["Ann", " Ben "],
              "checklist": [{"text": "passport", "done": False}]}


def _trip_ids(uid) -> list[str]:
    trips = db.get_trips(uid)
    return [] if trips.empty else [str(i) for i in trips["id"]]


def _typed(response):
    """The typed error BODY under the real-app wiring (http_error): the
    stub client registers the same handlers as server.desktop.app, so
    service rejections surface as {"error": {code, message, details}}."""
    return response.json()["error"]


# ── Create: wire shape + GET reflection + revision bump ───────────────────────

def test_create_trip_reflects_on_get_with_revision_and_audit(users):
    uid = users[0]
    # data_revision starts at a random 52-bit seed (db User default), so the
    # pin compares against the getter, not a literal.
    revision_before = db.get_data_revision(uid)
    with _mutation_client(uid) as client:
        created = _create(client, _TRIP_BODY)

    assert created.status_code == 200, created.json()
    body = created.json()
    assert set(body) == {"changed", "revision", "affected_ids", "undo_token",
                         "message", "trip_id"}
    assert body["changed"] is True
    assert body["undo_token"] is None
    assert body["trip_id"] in _trip_ids(uid)
    assert body["affected_ids"] == [body["trip_id"]]
    assert body["revision"] == revision_before + 1   # the wrapper's bump
    assert body["message"] == "Trip **Lisbon** created."   # legacy flash wording
    TravelMutationResponse(**body)        # response model round-trips

    with _client(uid) as reader:
        view = reader.get(_TRAVEL).json()
    trip = next(t for t in view["trips"] if t["id"] == body["trip_id"])
    assert trip["name"] == "Lisbon"
    assert trip["destination"] == "Lisbon, Portugal"
    assert trip["start_date"] == "2026-10-01"
    assert trip["end_date"] == "2026-10-08"
    assert trip["envelope_eur"] == 1000.0
    assert trip["envelope_currency"] == "EUR"   # NULL envelope -> reader fallback
    assert trip["dest_currency"] == "EUR"
    assert (trip["checklist_done"], trip["checklist_total"]) == (0, 1)
    assert trip["revision"] == 1          # db.add_trip's own row revision
    assert trip["status"] in ("PAST", "ACTIVE", "UPCOMING")

    # audit trail: the delegate's CREATE row, exact table/action (the
    # account's REGISTER row is filtered out)
    audit = db.get_audit_log(uid, limit=10)
    assert set(audit["action"]) == {"CREATE", "REGISTER"}
    trips_audit = audit[audit["table_name"] == "trips"]
    assert set(trips_audit["action"]) == {"CREATE"}
    assert set(trips_audit["record_id"]) == {body["trip_id"]}


def test_create_trip_minimal_body_defaults_to_legacy_shape(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        created = _create(client, {"name": "  Someday  "})

    assert created.status_code == 200, created.json()
    trip_id = created.json()["trip_id"]
    # the name is stripped (legacy strips before add_trip)
    trips = db.get_trips(uid)
    row = trips.loc[trips["id"] == trip_id].iloc[0]
    assert row["name"] == "Someday"
    assert row["destination"] == ""
    assert row["envelope_eur"] == 0.0
    assert row["dest_currency"] == "EUR"
    assert row["envelope_currency"] is None   # legacy dialog never passes it
    assert list(row["participants_json"] or []) == []
    assert list(row["checklist_json"] or []) == []


# ── Validation matrix: EXACT typed messages ───────────────────────────────────

def test_create_blank_name_gets_the_exact_legacy_guard(users):
    with _mutation_client(users[0]) as client:
        response = _create(client, dict(_TRIP_BODY, name="   "))

    assert response.status_code == 422
    assert _typed(response) == {
        "code": "MUTATION_REJECTED", "details": None,
        "message": "A name and a valid date range are required."}
    assert _trip_ids(users[0]) == []


def test_create_inverted_dates_get_the_exact_legacy_guard(users):
    with _mutation_client(users[0]) as client:
        response = _create(client, dict(_TRIP_BODY,
                                        start_date="2026-10-08",
                                        end_date="2026-10-01"))

    assert response.status_code == 422
    assert _typed(response) == {
        "code": "MUTATION_REJECTED", "details": None,
        "message": "A name and a valid date range are required."}
    assert _trip_ids(users[0]) == []


def test_create_envelope_bounds_use_the_sync_wording(users):
    detail = {"code": "MUTATION_REJECTED", "details": None,
              "message": f"envelope_eur must be >= 0 and <= {MAX_AMOUNT:g}"}
    with _mutation_client(users[0]) as client:
        over = _create(client, dict(_TRIP_BODY,
                                    envelope_eur=MAX_AMOUNT + 0.01))
        negative = _create(client, dict(_TRIP_BODY, envelope_eur=-1.0))
    assert over.status_code == negative.status_code == 422
    assert _typed(over) == detail
    assert _typed(negative) == detail
    assert _trip_ids(users[0]) == []


def test_create_unsupported_currencies_are_rejected(users):
    supported = ", ".join(SUPPORTED_CURRENCIES)
    with _mutation_client(users[0]) as client:
        bad_local = _create(client, dict(_TRIP_BODY, dest_currency="XX"))
        bad_envelope = _create(client, dict(_TRIP_BODY,
                                            envelope_currency="XX"))
    assert bad_local.status_code == bad_envelope.status_code == 422
    assert _typed(bad_local) == {
        "code": "MUTATION_REJECTED", "details": None,
        "message": f"Unsupported currency 'XX'. Choose one of: {supported}."}
    assert _typed(bad_envelope) == _typed(bad_local)


def test_create_participants_validation_is_the_sync_validator(users):
    native = {"code": "MUTATION_REJECTED", "details": None,
              "message": "participants_json must be a list of short strings"}
    with _mutation_client(users[0]) as client:
        # over-long participant (transport list[str] passes it through)
        long_one = _create(client, dict(_TRIP_BODY, participants=["x" * 501]))
        # over the sync's 100-item cap
        too_many = _create(client, dict(_TRIP_BODY,
                                        participants=[f"p{i}" for i in range(101)]))
        # wrong shape at the transport layer -> VALIDATION_ERROR envelope
        wrong = _mpost(client, _TRIPS, dict(_TRIP_BODY, participants="solo"))
        non_str = _mpost(client, _TRIPS, dict(_TRIP_BODY, participants=[42]))

    for response in (long_one, too_many):
        assert response.status_code == 422, response.json()
        assert _typed(response) == native, response.json()
    for response in (wrong, non_str):
        assert response.status_code == 422, response.json()
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _trip_ids(users[0]) == []


def test_create_checklist_validation_is_the_sync_validator(users):
    native = {"code": "MUTATION_REJECTED", "details": None,
              "message": "checklist_json must be a list of {text, done} items"}
    bad_items = [
        [{"text": "x", "done": False}] * 101,            # over the cap
        [{"text": "x", "done": False, "nope": 1}],       # unknown item key
        [{"text": 5, "done": False}],                    # non-string text
        [{"text": "x", "done": "yes"}],                  # non-bool done
    ]
    with _mutation_client(users[0]) as client:
        for items in bad_items:
            response = _create(client, dict(_TRIP_BODY, checklist=items))
            assert response.status_code == 422, response.json()
            assert _typed(response) == native, items
        # a non-dict item cannot even reach the service: transport envelope
        transport = _mpost(client, _TRIPS,
                           dict(_TRIP_BODY, checklist=["not a dict"]))
    assert transport.status_code == 422
    assert transport.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _trip_ids(users[0]) == []


def test_create_destination_beyond_the_old_read_cap_round_trips(users):
    """THE brick scenario, fixed read-side (audit_log P3 precedent): a
    300-char destination is inside the transport's 500 write cap (sync
    parity), so create MUST succeed — and the READ model must then serve
    the stored string verbatim. The old max_length=200 READ cap let the
    write land and then 500ed the whole GET /travel (delete button on a
    broken read). RED-first pin: this failed with a 500 until the read
    cap came off."""
    uid = users[0]
    with _mutation_client(uid) as client:
        created = _create(client, dict(_TRIP_BODY, destination="x" * 300))
        assert created.status_code == 200, created.json()
        trip_id = created.json()["trip_id"]

    with _client(uid) as reader:
        response = reader.get(_TRAVEL)
    assert response.status_code == 200, response.text
    trip = next(t for t in response.json()["trips"] if t["id"] == trip_id)
    assert trip["destination"] == "x" * 300


def test_read_serves_oversized_legacy_rows_intact(users):
    """The READ model serves what is stored even BEYOND the sync write cap
    (audit_log P3 precedent): a simulated legacy/sync row with a >500-char
    destination AND a >500-char checklist text must render intact, not
    fail response validation and 500 the whole GET /travel. Seeded via
    db.update_trip directly — the owning write delegate — read-fixture
    style (the db.log_audit seed precedent), because no API may WRITE
    past STR_MAX=500. RED-first pin: this failed with a 500 until the
    read caps came off."""
    uid = users[0]
    trip_id = _trip(uid, "Legacy row")
    assert db.update_trip(uid, trip_id, {
        # a >120-char NAME too: the legacy dialog's Trip-name text_input is
        # unbounded, and the old read cap of 120 bricked GET the same way
        "name": "n" * 600,
        "destination": "d" * 501,
        "checklist_json": [{"text": "c" * 501, "done": False}]})

    with _client(uid) as reader:
        response = reader.get(_TRAVEL)
    assert response.status_code == 200, response.text
    trip = next(t for t in response.json()["trips"] if t["id"] == trip_id)
    assert trip["name"] == "n" * 600
    assert trip["destination"] == "d" * 501
    assert (trip["checklist_done"], trip["checklist_total"]) == (0, 1)
    assert trip["checklist"] == [{"text": "c" * 501, "done": False}]


def test_create_destination_write_cap_is_the_sync_500(users):
    """WRITES keep the sync STR_MAX=500 cap (transport VALIDATION_ERROR,
    loc body.destination): a 501-char destination is rejected at the door,
    writes nothing, and the read stays healthy."""
    uid = users[0]
    with _mutation_client(uid) as client:
        over = _create(client, dict(_TRIP_BODY, destination="x" * 501))

    assert over.status_code == 422, over.json()
    body = over.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["details"][0]["loc"] == ["body", "destination"]
    assert _trip_ids(uid) == []          # nothing written
    with _client(uid) as reader:
        assert reader.get(_TRAVEL).status_code == 200


def test_create_rejection_releases_the_key_for_the_corrected_payload(users):
    """PRE-commit rejection: the claim is released (burn-safe), so the same
    key retries into success once the payload is valid (household pin)."""
    uid = users[0]
    with _mutation_client(uid) as client:
        rejected = _create(client, dict(_TRIP_BODY, name="   "),
                           key="travel-create-1")
        ok = _create(client, _TRIP_BODY, key="travel-create-1")
    assert rejected.status_code == 422
    assert ok.status_code == 200, ok.json()
    assert len(_trip_ids(uid)) == 1


# ── Update: checklist + destination + participants ONLY ───────────────────────

def test_update_trip_checklist_destination_and_participants(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        revision_after_create = db.get_data_revision(uid)

        checklist = _mpost(client, f"{_TRIPS}/{trip_id}/update", {
            "checklist": [{"text": "passport", "done": True},
                          {"text": "camera", "done": False}]})
        assert checklist.status_code == 200, checklist.json()
        assert checklist.json()["changed"] is True
        assert checklist.json()["trip_id"] == trip_id
        assert checklist.json()["affected_ids"] == [trip_id]
        assert checklist.json()["revision"] == revision_after_create + 1

        dest = _mpost(client, f"{_TRIPS}/{trip_id}/update", {
            "destination": "Lisbon, Portugal (picked)",
            "participants": ["Ann", "Ben"]})
        assert dest.status_code == 200, dest.json()
        assert dest.json()["revision"] == revision_after_create + 2

    with _client(uid) as reader:
        trip = next(t for t in reader.get(_TRAVEL).json()["trips"]
                    if t["id"] == trip_id)
    assert (trip["checklist_done"], trip["checklist_total"]) == (1, 2)
    assert trip["destination"] == "Lisbon, Portugal (picked)"
    assert trip["revision"] == 3          # add_trip=1 + two updates

    audit = db.get_audit_log(uid, limit=10)
    trips_audit = list(audit[audit["table_name"] == "trips"]["action"])
    assert trips_audit == ["UPDATE", "UPDATE", "CREATE"]


def test_update_empty_body_is_rejected(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        response = _mpost(client, f"{_TRIPS}/{trip_id}/update", {})
    assert response.status_code == 422
    assert _typed(response)["code"] == "MUTATION_REJECTED"


def test_update_checklist_validation_is_the_sync_validator(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        response = _mpost(client, f"{_TRIPS}/{trip_id}/update", {
            "checklist": [{"text": "x", "done": False, "nope": 1}]})
    assert response.status_code == 422
    assert _typed(response) == {
        "code": "MUTATION_REJECTED", "details": None,
        "message": "checklist_json must be a list of {text, done} items"}


def test_update_destination_write_cap_is_the_sync_500(users):
    """The same sync STR_MAX=500 write cap on the update line: a 501-char
    destination is a transport VALIDATION_ERROR (loc body.destination) and
    the stored destination is untouched — not a service MUTATION_REJECTED,
    and never a silent 200 that stores past sync acceptance."""
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        response = _mpost(client, f"{_TRIPS}/{trip_id}/update",
                          {"destination": "x" * 501})
    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert response.json()["error"]["message"] == "Request validation failed"
    assert response.json()["error"]["details"][0]["loc"] == [
        "body", "destination"]
    trips = db.get_trips(uid)
    row = trips.loc[trips["id"] == trip_id].iloc[0]
    assert row["destination"] == "Lisbon, Portugal"   # unchanged


def test_update_or_delete_a_foreign_trip_is_404(users):
    owner, stranger = users
    with _mutation_client(owner) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]

    with _mutation_client(stranger) as other:
        updated = _mpost(other, f"{_TRIPS}/{trip_id}/update",
                         {"destination": "hijacked"})
        deleted = _mpost(other, f"{_TRIPS}/{trip_id}/delete")
    assert updated.status_code == deleted.status_code == 404
    assert _typed(updated) == {"code": "TRIP_NOT_FOUND", "details": None,
                               "message": "Trip not found."}
    assert _typed(deleted) == _typed(updated)
    # the owner's trip is untouched
    trips = db.get_trips(owner)
    row = trips.loc[trips["id"] == trip_id].iloc[0]
    assert row["destination"] == "Lisbon, Portugal"


def test_update_unknown_trip_is_404(users):
    with _mutation_client(users[0]) as client:
        response = _mpost(client, f"{_TRIPS}/{uuid.uuid4()}/update",
                          {"destination": "nowhere"})
    assert response.status_code == 404
    assert _typed(response) == {"code": "TRIP_NOT_FOUND", "details": None,
                                "message": "Trip not found."}


@pytest.mark.parametrize("action,body", [
    ("update", {"checklist": []}), ("delete", {})])
def test_a_stale_trip_change_saves_nothing(users, action, body):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        path = f"{_TRIPS}/{trip_id}"
        missing = client.post(f"{path}/{action}", json=body,
                              headers={"X-CSRF-Token": "t"})
        assert (missing.status_code, _typed(missing)["code"]) == (
            428, "TRIP_REVISION_REQUIRED")
        # Another window adds an item after this page was loaded.
        other = _mpost(client, f"{path}/update", {"checklist": [
            {"text": "passport", "done": False}, {"text": "map", "done": False}]})
        assert other.status_code == 200
        stale = _mpost(client, f"{path}/{action}", body, key="k", revision="1")
        assert (stale.status_code, _typed(stale)["code"]) == (
            409, "TRIP_REVISION_CONFLICT")
        [trip] = client.get(_TRAVEL).json()["trips"]
        assert (trip["checklist_total"], trip["revision"]) == (2, 2)
        # After a reload the same key works, and a repeat replays.
        first = _mpost(client, f"{path}/{action}", body, key="k", revision="2")
        again = _mpost(client, f"{path}/{action}", body, key="k", revision="2")
        assert first.status_code == again.status_code == 200
        assert first.json() == again.json()


# ── Delete: soft delete + expense unlink ──────────────────────────────────────

def test_delete_trip_unlinks_expenses_and_stops_the_spend(users):
    uid = users[0]
    today = date.today()
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
    _expense(uid, today - timedelta(days=1), "Travel", 42.5, "flight",
             trip_id=trip_id)

    with _mutation_client(uid) as client:
        deleted = _mpost(client, f"{_TRIPS}/{trip_id}/delete")

    assert deleted.status_code == 200, deleted.json()
    assert deleted.json()["changed"] is True
    assert deleted.json()["trip_id"] == trip_id
    assert deleted.json()["affected_ids"] == [trip_id]
    # the trip is gone from the read model …
    with _client(uid) as reader:
        view = reader.get(_TRAVEL).json()
    assert all(t["id"] != trip_id for t in view["trips"])
    # … and the linked expense is UNLINKED in storage (delegate semantics)
    expenses = db.get_expenses(uid)
    assert expenses.loc[expenses["description"] == "flight"]["trip_id"].isna().all()
    # audit DELETE row (REGISTER filtered out; newest first)
    audit = db.get_audit_log(uid, limit=10)
    trips_audit = audit[audit["table_name"] == "trips"]
    assert list(trips_audit["action"]) == ["DELETE", "CREATE"]
    assert trips_audit.iloc[0]["record_id"] == trip_id


def test_delete_twice_is_a_keyless_404(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        first = _mpost(client, f"{_TRIPS}/{trip_id}/delete")
        again = _mpost(client, f"{_TRIPS}/{trip_id}/delete")
    assert first.status_code == 200
    assert again.status_code == 404
    assert _typed(again) == {"code": "TRIP_NOT_FOUND", "details": None,
                             "message": "Trip not found."}


def test_keyed_delete_replay_is_byte_identical_while_keyless_is_404(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        first = _mpost(client, f"{_TRIPS}/{trip_id}/delete", key="del-1")
        replay = _mpost(client, f"{_TRIPS}/{trip_id}/delete", key="del-1")
        keyless = _mpost(client, f"{_TRIPS}/{trip_id}/delete")
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()      # the cached outcome replays
    assert keyless.status_code == 404


# ── Idempotency: create replays, key reuse, actor scoping ─────────────────────

def test_create_idempotent_replay_is_byte_identical_without_duplicates(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        first = _create(client, _TRIP_BODY, key="travel-create-2")
        replay = _create(client, _TRIP_BODY, key="travel-create-2")
        mismatch = _create(client, dict(_TRIP_BODY, name="Other"),
                           key="travel-create-2")
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()      # byte-identical replay
    assert mismatch.status_code == 409
    assert _typed(mismatch) == {
        "code": "IDEMPOTENCY_KEY_REUSED", "details": None,
        "message": "Idempotency key reused with a different payload"}
    assert len(_trip_ids(uid)) == 1           # no duplicate trip


def test_create_keys_are_actor_scoped(users):
    first, second = users
    with _mutation_client(first) as mine:
        own = _create(mine, _TRIP_BODY, key="travel-shared-key")
    with _mutation_client(second) as theirs:
        foreign = _create(theirs, _TRIP_BODY, key="travel-shared-key")
    assert own.status_code == foreign.status_code == 200
    assert own.json()["trip_id"] != foreign.json()["trip_id"]
    assert len(_trip_ids(first)) == 1 and len(_trip_ids(second)) == 1


def test_keyed_update_replay_is_byte_identical(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        trip_id = _create(client, _TRIP_BODY).json()["trip_id"]
        first = _mpost(client, f"{_TRIPS}/{trip_id}/update",
                       {"checklist": [{"text": "map", "done": False}]},
                       key="upd-1")
        replay = _mpost(client, f"{_TRIPS}/{trip_id}/update",
                        {"checklist": [{"text": "map", "done": False}]},
                        key="upd-1")
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()
    trips = db.get_trips(uid)
    row = trips.loc[trips["id"] == trip_id].iloc[0]
    assert row["revision"] == 2               # add_trip + ONE update


# ── CSRF + real-app auth controls ─────────────────────────────────────────────

def test_travel_mutations_require_csrf(users):
    uid = users[0]
    with _mutation_client(uid) as client:
        for path, body in ((_TRIPS, _TRIP_BODY),
                           (f"{_TRIPS}/00000000-0000-0000-0000-000000000001/update",
                            {"destination": "x"}),
                           (f"{_TRIPS}/00000000-0000-0000-0000-000000000001/delete",
                            {})):
            response = _mpost(client, path, body, csrf=False)
            assert response.status_code == 403, path
            assert _typed(response) == {
                "code": "CSRF_INVALID", "details": None,
                "message": "CSRF token is missing or invalid"}
    assert _trip_ids(uid) == []               # nothing written


def test_travel_mutation_routes_require_authentication():
    from server.desktop.app import app

    with TestClient(app) as client:
        for path, body in ((_TRIPS, {"name": "X"}),
                           (f"{_TRIPS}/00000000-0000-0000-0000-000000000001/update",
                            {}),
                           (f"{_TRIPS}/00000000-0000-0000-0000-000000000001/delete",
                            {})):
            response = client.post(path, json=body)
            assert response.status_code == 401, path
            assert response.json() == {
                "error": {"code": "UNAUTHENTICATED",
                          "message": "Authentication required",
                          "details": None}}


def test_travel_create_unknown_extra_field_is_rejected(users):
    with _mutation_client(users[0]) as client:
        response = _mpost(client, _TRIPS, dict(_TRIP_BODY, mystery=1))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
