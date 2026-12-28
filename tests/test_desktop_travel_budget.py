"""Travel budget, pacing, places and weather on the desktop (NJO-45)."""

import os
from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

import db
import services.travel_apis as travel_apis
from services.travel_queries import trip_pace_series
from tests.plan_client import code, signed_in

TODAY = date.today()
YEAR = {"start": f"{TODAY.year}-01-01", "through": f"{TODAY.year}-12-31"}
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture()
def travel():
    with signed_in("travel_budget", "/api/web/v1/travel") as client:
        yield client


def _spend(uid, day, amount, category="Travel", subcategory="", trip_id=None):
    db.add_expense(uid, {
        "date": day, "category": category, "subcategory": subcategory,
        "description": "x", "amount": amount, "currency": "EUR",
        "amount_eur": amount, "trip_id": trip_id})


def _trip(uid, name, start, end, envelope=700.0, **extra):
    return db.add_trip(uid, {
        "name": name, "start_date": TODAY + timedelta(days=start),
        "end_date": TODAY + timedelta(days=end), "envelope_eur": envelope,
        **extra})


def _save_goal(uid, amount, goal="Vacation / Travel"):
    db.add_savings(uid, {"date": TODAY, "goal_name": goal, "target": 0.0,
                         "target_eur": 0.0, "deposited": amount,
                         "deposited_eur": amount, "currency": "EUR"})


def _get(travel, path="", **params):
    response = travel.client.get(travel.url + path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _trips(travel):
    return {trip["name"]: trip for trip in _get(travel)["trips"]}


def test_settings_save_needs_the_current_revision_and_replays(travel):
    before = _get(travel, "/settings")
    assert before["budget_eur"] == 0
    assert before["categories"] == ["Travel › "]
    assert "Travel › Hotels & Lodging" in before["options"]

    body = {"budget_eur": 3650,
            "categories": ["Travel › Hotels & Lodging", "Dining Out › "]}
    assert code(travel.send("POST", "/settings", body)) == (
        428, "TRAVEL_REVISION_REQUIRED")
    saved = travel.send("POST", "/settings", body, rev=before["revision"], key="a")
    assert saved.status_code == 200, saved.text
    assert travel.send("POST", "/settings", body, rev=before["revision"],
                       key="a").json() == saved.json()
    assert code(travel.send("POST", "/settings", body, rev=before["revision"],
                            key="b")) == (409, "TRAVEL_REVISION_CONFLICT")

    after = _get(travel, "/settings")
    assert (after["budget_eur"], after["categories"]) == (3650, body["categories"])
    # The legacy page and the phone read the same stored fields.
    stored = db.get_settings(travel.user_id)
    assert (stored["travel_budget"], stored["travel_categories"]) == (
        3650.0, body["categories"])


def test_settings_reject_bad_values_and_keep_an_old_entry(travel):
    db.save_settings(travel.user_id, {"travel_categories": ["Old trips", "Travel"]})
    current = _get(travel, "/settings")
    assert current["categories"] == ["Old trips", "Travel › "]
    assert "Old trips" in current["options"]
    for body, status in [
            ({"budget_eur": -1, "categories": []}, 422),
            ({"budget_eur": 1, "categories": ["Nothing › "]}, 422),
            ({"budget_eur": 1, "categories": ["Old trips"]}, 200)]:
        assert travel.send("POST", "/settings", body,
                           rev=current["revision"]).status_code == status


def test_overview_prorates_the_budget_and_groups_by_month(travel):
    uid = travel.user_id
    db.save_settings(uid, {"travel_budget": 366.0})
    _spend(uid, date(2024, 1, 31), 10)
    _spend(uid, date(2024, 2, 1), 20)
    _spend(uid, date(2024, 2, 29), 30)
    _spend(uid, date(2024, 2, 10), 500, category="Groceries")
    _spend(uid, date(2023, 12, 31), 40)

    february = _get(travel, "/overview", start="2024-02-01", through="2024-02-29")
    assert february["spent_eur"] == 50
    assert february["budget_eur"] == pytest.approx(29)     # leap year: 1 per day
    assert february["vacation_saved_eur"] is None
    turn = _get(travel, "/overview", start="2023-12-31", through="2024-02-29")
    assert turn["months"] == [
        {"month": "2023-12", "spent_eur": 40}, {"month": "2024-01", "spent_eur": 10},
        {"month": "2024-02", "spent_eur": 50}]
    assert turn["budget_eur"] == pytest.approx(366 / 365 + 60)
    assert turn["years"] == [TODAY.year, 2024, 2023]

    inverted = travel.client.get(travel.url + "/overview", params={
        "start": "2024-02-02", "through": "2024-02-01"})
    assert code(inverted) == (422, "VALIDATION_ERROR")
    assert inverted.json()["error"]["message"] == "Through must be on or after From."


def test_trip_spend_uses_travel_rows_in_the_dates_and_links(travel):
    uid = travel.user_id
    trip = _trip(uid, "Now", -2, 4)
    other = _trip(uid, "Other", 30, 31)
    _spend(uid, TODAY - timedelta(days=2), 100)
    _spend(uid, TODAY, 50)
    _spend(uid, TODAY, 7, category="Groceries")              # not travel
    _spend(uid, TODAY + timedelta(days=1), 1000)             # after today
    _spend(uid, TODAY - timedelta(days=3), 2000)             # before the trip
    _spend(uid, TODAY, 60, trip_id=other)                    # paid for "Other"
    _spend(uid, TODAY - timedelta(days=20), 25, category="Groceries", trip_id=trip)

    trips = _trips(travel)
    assert (trips["Now"]["spent_eur"], trips["Other"]["spent_eur"]) == (175, 60)
    assert trips["Now"]["pace_series"][0]["spent_eur"] == 25
    assert trips["Now"]["pace_series"][-1]["spent_eur"] == 175


def test_overlapping_trips_count_an_expense_once_in_the_total(travel):
    _trip(travel.user_id, "A", -2, 2)
    _trip(travel.user_id, "B", -1, 3)
    _spend(travel.user_id, TODAY, 50)
    assert [t["spent_eur"] for t in _trips(travel).values()] == [50, 50]
    assert _get(travel)["total_spent_eur"] == 50


def test_pacing_matches_the_legacy_line(travel):
    uid = travel.user_id
    _trip(uid, "Now", -2, 4)                                 # day 3 of 7
    _trip(uid, "Past", -20, -11, envelope=100.0)
    _trip(uid, "Free", -1, 1, envelope=0.0)
    _spend(uid, TODAY - timedelta(days=2), 300)

    trips = _trips(travel)
    now = trips["Now"]
    assert (now["days"], now["elapsed_days"], now["per_day_eur"]) == (7, 3, 100)
    assert (now["planned_to_date_eur"], now["pace"]) == (300, "on")
    legacy = trip_pace_series(db.get_expenses(uid), ["Travel"],
                              TODAY - timedelta(days=2), TODAY, 700.0,
                              planned_end_inclusive=TODAY + timedelta(days=4))
    assert now["pace_series"] == [
        {"date": str(day.date()), "spent_eur": pytest.approx(row["spent"]),
         "planned_eur": pytest.approx(row["ideal pace"])}
        for day, row in legacy.iterrows()]
    assert (trips["Past"]["pace"], len(trips["Past"]["pace_series"])) == ("none", 11)
    assert trips["Free"]["pace"] == "none"

    _spend(uid, TODAY, 0.5)
    assert _trips(travel)["Now"]["pace"] == "fast"


def test_savings_gap_only_for_an_upcoming_trip(travel):
    uid = travel.user_id
    _trip(uid, "Later", 61, 65, envelope=1000.0)
    _trip(uid, "Soon", 1, 2, envelope=1000.0)
    _trip(uid, "Now", -1, 2, envelope=1000.0)
    _save_goal(uid, 400.0)
    _save_goal(uid, 5000.0, goal="Emergency Fund")

    trips = _trips(travel)
    assert trips["Later"]["savings_gap_eur"] == 600
    assert trips["Later"]["savings_per_month_eur"] == pytest.approx(600 / (61 / 30.4))
    # Less than half a month away: the rate is for half a month.
    assert trips["Soon"]["savings_per_month_eur"] == 1200
    assert trips["Now"]["savings_gap_eur"] == 0
    assert _get(travel, "/overview", **YEAR)["vacation_saved_eur"] == 400

    _save_goal(uid, 600.0)
    assert _trips(travel)["Later"]["savings_gap_eur"] == 0


def test_a_trip_without_dates_has_no_pacing(travel):
    db.add_trip(travel.user_id, {"name": "Someday", "envelope_eur": 10.0})
    someday = _trips(travel)["Someday"]
    assert (someday["days"], someday["pace_series"], someday["spent_eur"]) == (0, [], 0)


@pytest.mark.parametrize("start", [date(1, 1, 1), date(1600, 1, 1)])
def test_a_stored_trip_from_long_ago_still_loads_and_can_be_deleted(travel, start):
    _spend(travel.user_id, TODAY, 20.0)
    trip_id = db.add_trip(travel.user_id, {
        "name": "Old", "start_date": start, "end_date": TODAY,
        "envelope_eur": 100.0})
    trip = _trips(travel)["Old"]
    assert (trip["pace_series"], trip["spent_eur"]) == ([], 20.0)
    assert travel.send("POST", f"/trips/{trip_id}/delete", {},
                       rev=str(trip["revision"])).status_code == 200
    assert _trips(travel) == {}


def test_a_new_trip_starts_in_1900_or_later(travel):
    body = {"name": "Typo", "start_date": "0202-05-01", "end_date": "2026-05-04"}
    response = travel.send("POST", "/trips", body)
    assert code(response) == (422, "MUTATION_REJECTED")
    assert "1900" in response.json()["error"]["message"]


def test_place_and_weather_send_only_the_search_and_the_trip_window(
        travel, monkeypatch):
    urls = []
    answers = {
        "nominatim": [{"display_name": "Lisbon, Portugal", "lat": "38.7",
                       "lon": "-9.1"}],
        "open-meteo": {"daily": {
            "time": ["2030-01-01", "2030-01-02"],
            "temperature_2m_max": [21.4, None], "temperature_2m_min": [12, 11],
            "precipitation_sum": [0, 3.2], "weather_code": [1, 61]}}}
    online = False

    def fetch(url):
        urls.append(url)
        return next((answer for host, answer in answers.items()
                     if online and host in url), None)

    monkeypatch.setattr(travel_apis, "_fetch_json", fetch)
    travel_apis.geocode_destination.clear()
    travel_apis.destination_forecast.clear()
    trip = db.add_trip(travel.user_id, {
        "name": "Secret name", "destination": "lisbon",
        "start_date": date(2030, 1, 1), "end_date": date(2030, 1, 2),
        "envelope_eur": 10.0})
    weather = f"/trips/{trip}/weather"

    assert travel.client.get(travel.url + weather).status_code == 422
    assert urls == []                                # nothing without a place
    assert _get(travel, "/places", q="lisbon") == []            # offline
    online = True
    assert _get(travel, "/places", q="lisbon") == [
        {"name": "Lisbon, Portugal", "latitude": 38.7, "longitude": -9.1}]

    update = f"/trips/{trip}/update"
    assert travel.send("POST", update, {
        "latitude": 38.7, "longitude": -9.1}, rev="1").status_code == 422
    assert travel.send("POST", update, {
        "destination": "Lisbon, Portugal", "latitude": 38.7,
        "longitude": -9.1}, rev="1").status_code == 200
    saved = _trips(travel)["Secret name"]
    assert (saved["destination"], saved["latitude"], saved["longitude"]) == (
        "Lisbon, Portugal", 38.7, -9.1)
    assert saved["geocoded_at"]

    online = False
    assert _get(travel, weather) == []
    online = True
    assert _get(travel, weather) == [
        {"date": "2030-01-01", "t_max": 21.4, "t_min": 12, "precip_mm": 0},
        {"date": "2030-01-02", "t_max": None, "t_min": 11, "precip_mm": 3.2}]
    assert "Secret" not in "".join(urls)
    assert code(travel.client.get(travel.url + "/trips/nope/weather")) == (
        404, "TRIP_NOT_FOUND")

    # Another destination without coordinates: the old weather must go.
    travel.send("POST", update, {"destination": "Porto"}, rev="2")
    assert _trips(travel)["Secret name"]["latitude"] is None


def test_the_numbers_match_the_legacy_page(travel):
    uid = travel.user_id
    db.save_settings(uid, {"travel_budget": 3650.0})
    _trip(uid, "Now", -2, 4)
    _spend(uid, TODAY, 450)
    _save_goal(uid, 400.0)

    page = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
    for key, value in {
            "authenticated": True, "user_id": uid, "username": "travel_budget",
            "display_name": "T", "household_id": None,
            "onboarding_complete": True, "onboarding_step": 0}.items():
        page.session_state[key] = value
    page.run()
    page.switch_page(os.path.join(ROOT, "app_pages", "travel.py"))
    page.run()
    assert not page.exception
    metrics = {metric.label: metric for metric in page.metric}

    now = _trips(travel)["Now"]
    overview = _get(travel, "/overview", **YEAR)
    assert metrics["Spent to date"].value == f"€{now['spent_eur']:,.2f}"
    assert metrics["Pacing"].value == "Spending faster than plan"
    assert now["pace"] == "fast"
    assert metrics["Saved towards vacation"].value == (
        f"€{overview['vacation_saved_eur']:,.2f}")
    share = overview["spent_eur"] / overview["budget_eur"] * 100
    assert any(f"**{share:.0f}%** of the prorated" in item.value
               for item in page.markdown)
