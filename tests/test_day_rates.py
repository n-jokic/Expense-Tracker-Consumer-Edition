"""An expense uses the exchange rate of its own day (NJO-138). All data is
invented."""

import json
from datetime import date, datetime, timedelta

import pytest
import time_machine

import db
import rates
import sync_core
from services import bank_import_commands, commands, daily_jobs, day_rates

JAN = date(2026, 1, 15)
OLD = date(2019, 3, 5)


@pytest.fixture()
def user(desktop):
    uid = desktop.user_id
    db.save_settings(uid, {"currency_rates": {"USD": 1.25, "RSD": 118.0}})
    with db.get_session() as s:
        s.query(db.DailyRate).delete()
        s.add_all([db.DailyRate(day=JAN, currency="USD", rate=1.0),
                   db.DailyRate(day=JAN, currency="RSD", rate=100.0),
                   db.DailyRate(day=date(2026, 2, 2), currency="USD", rate=2.0)])
    yield uid
    with db.get_session() as s:
        s.query(db.DailyRate).delete()


def _row(uid, rid):
    with db.get_session() as s:
        row = s.get(db.Expense, rid)
        return row.amount, row.currency, row.amount_eur, row.date


def _add(uid, day=JAN, currency="USD", **extra):
    result = commands.add_expense(uid, description="Hotel", amount=100.0,
                                  currency=currency, category="Other", date=day, **extra)
    return result.affected_ids[0], result


def _sync(uid, rid, base=None, **fields):
    return sync_core.apply_changes(
        uid, [{"table": "expenses", "id": rid, "fields": fields}], base)


# ── Which rate ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("day,eur", [
    (JAN, 100.0),
    (JAN + timedelta(days=3), 100.0),      # a weekend: the last earlier day
    (date(2026, 2, 1), 80.0),              # 17 days later: too old, the latest rate
    (date(2026, 2, 2), 50.0),
    (JAN - timedelta(days=1), 80.0),       # never a later day
    (OLD, 80.0),
])
def test_the_rate_of_the_day_or_of_the_last_earlier_day(user, day, eur):
    rid, result = _add(user, day)
    assert _row(user, rid)[2] == eur
    assert (result.note is not None) == (eur == 80.0)


def test_today_and_later_use_the_latest_rate(user):
    with db.get_session() as s:
        s.add(db.DailyRate(day=date.today(), currency="USD", rate=5.0))
    for day in (date.today(), date.today() + timedelta(days=2)):
        rid, result = _add(user, day)
        assert (_row(user, rid)[2], result.note) == (80.0, None)


# ── Desktop form ──────────────────────────────────────────────────────────────

def test_the_form_says_that_it_used_the_latest_rate(user, desktop):
    def post(day, key):
        return desktop.post("/activity/expenses", {
            "description": "Hotel", "amount": 100.0, "currency": "USD",
            "category": "Other", "date": day.isoformat()}, key=key).json()["message"]
    assert post(JAN, "day-1") == "Expense added."
    assert post(OLD, "day-2") == (
        "Expense added. There is no USD exchange rate for 2019-03-05, so the EUR "
        "value uses the latest rate.")
    assert post(OLD, "day-2").endswith("uses the latest rate.")  # a retry


def test_a_new_day_amount_or_currency_changes_the_eur_value(user):
    rid, _ = _add(user)
    commands.update_expense(user, rid, {"date": date(2026, 2, 2)})
    assert _row(user, rid)[2] == 50.0
    commands.update_expense(user, rid, {"amount": 50.0})
    assert _row(user, rid)[2] == 25.0
    commands.update_expense(user, rid, {"date": JAN, "currency": "RSD"})
    assert _row(user, rid)[2] == 0.5
    result = commands.update_expense(user, rid, {"date": OLD})
    assert "RSD exchange rate for 2019-03-05" in result.note
    from services.undo import execute_undo
    assert execute_undo(result.undo_token.token_id).ok
    assert _row(user, rid) == (50.0, "RSD", 0.5, JAN)


def test_other_fields_and_an_existing_expense_keep_the_eur_value(user):
    rid = db.add_expense(user, {"date": JAN, "category": "Other", "description": "Old",
                                "amount": 100.0, "currency": "USD", "amount_eur": 91.0})
    commands.update_expense(user, rid, {
        "description": "New", "amount": 100.0, "currency": "USD", "date": JAN})
    assert _row(user, rid)[2] == 91.0
    _sync(user, rid, description="Phone", amount=100.0, currency="USD", date=JAN.isoformat())
    assert _row(user, rid)[2] == 91.0


def test_the_duplicate_warning_compares_the_typed_amount(user):
    db.add_expense(user, {"date": JAN, "category": "Other", "description": "Hotel",
                          "amount": 100.0, "currency": "USD", "amount_eur": 80.0})
    with pytest.raises(commands.DuplicateExpense):
        _add(user, reject_duplicate=True)


def test_a_repeated_bill_does_not_get_a_second_template(user):
    _add(user, date.today(), recurring=True)
    _add(user, JAN, recurring=True)
    with db.get_session() as s:
        assert [t.amount_eur for t in s.query(db.Recurring).filter_by(user_id=user)] == [80.0]


# ── Bank import ───────────────────────────────────────────────────────────────

def test_bank_import_uses_the_rate_of_each_row(user):
    content = (b"Date,Description,Amount,Currency\n"
               b"2026-01-15,Shop A,-100.00,USD\n"
               b"2026-02-02,Shop B,-100.00,USD\n"
               b"2019-03-05,Shop C,-100.00,USD\n"
               b"2019-03-05,Shop D,-100.00,EUR\n")
    preview = bank_import_commands.preview_bank_import(user, "bank.csv", content)
    assert [(r["amount_eur"], r["latest_rate"]) for r in preview["rows"]] == [
        (100.0, False), (50.0, False), (80.0, True), (100.0, False)]
    rows = [{k: r[k] for k in ("date", "description", "amount", "currency",
                               "category", "subcategory")} for r in preview["rows"]]
    result = bank_import_commands.apply_bank_import(user, rows)
    assert result["summary"]["imported"] == 4
    assert "1 of them use" in result["message"]
    frame = db.get_expenses(user).set_index("description")["amount_eur"]
    assert [frame[f"Shop {x}"] for x in "ABCD"] == [100.0, 50.0, 80.0, 100.0]


# ── Phone ─────────────────────────────────────────────────────────────────────

def test_a_phone_expense_uses_the_rate_of_its_day_and_a_retry_keeps_it(user):
    sent = {"date": JAN.isoformat(), "category": "Other", "description": "Taxi",
            "amount": 100.0, "currency": "USD", "amount_eur": 80.0}
    first = _sync(user, "phone-1", **sent)
    assert first["applied"] == [{"id": "phone-1", "table": "expenses", "status": "created"}]
    assert _row(user, "phone-1")[2] == 100.0
    with db.get_session() as s:
        s.get(db.DailyRate, (JAN, "USD")).rate = 1.1
    again = _sync(user, "phone-1", **sent)
    assert again["conflicts"] == again["failed"] == []
    assert _row(user, "phone-1")[2] == 100.0


def test_the_phone_changes_only_the_day_or_only_the_currency(user):
    rid, _ = _add(user)
    for _attempt in range(2):
        result = _sync(user, rid, date="2026-02-02")
        assert result["conflicts"] == result["failed"] == []
        assert _row(user, rid)[2] == 50.0
    _sync(user, rid, db._utcnow(), currency="RSD", date=JAN.isoformat())
    assert _row(user, rid)[2] == 1.0


def test_the_pc_tells_the_phone_that_it_used_the_latest_rate(user):
    created = _sync(user, "phone-2", date=OLD.isoformat(), category="Other",
                    description="Taxi", amount=100.0, currency="USD")
    assert created["applied"][0]["latest_rate"] is True
    edited = _sync(user, "phone-2", description="Cab")["applied"][0]
    assert "latest_rate" not in edited
    assert _sync(user, "phone-2", edited["base"], amount=10.0,
                 currency="USD")["applied"][0]["latest_rate"] is True


def test_keeping_the_phone_version_of_a_new_day_calculates_the_value(user):
    rid, _ = _add(user)
    cursor = "2020-01-01T00:00:00"  # the PC changed the row after the phone's last sync
    result = _sync(user, rid, cursor, date="2026-02-02")
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]
    with db.get_session() as s:
        conflict = s.query(db.SyncConflict).filter_by(user_id=user, record_id=rid).one()
        assert conflict.device_value == {"date": "2026-02-02"}
        conflict_id = conflict.id
    assert db.resolve_sync_conflict_atomic(user, conflict_id, "device")["applied"] is True
    assert _row(user, rid)[2:] == (50.0, date(2026, 2, 2))


# ── Loading the rates ─────────────────────────────────────────────────────────

class _Response:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


@time_machine.travel(datetime(2026, 7, 1, 12))  # on 1 January no day is missing
def test_the_history_loads_by_year_and_continues_after_a_failure(user, monkeypatch):
    with db.get_session() as s:
        s.query(db.DailyRate).delete()
    monkeypatch.setattr(day_rates, "HISTORY_START", date(date.today().year - 1, 3, 1))
    urls, offline = [], [False]

    def urlopen(req, timeout):
        urls.append(req.full_url)
        if offline[0]:
            raise OSError("network down")
        first = req.full_url.split("from=")[1][:10]
        quote = "RSD" if "/nbs/" in req.full_url else "USD"
        # The service starts a range with the last earlier rate.
        return _Response([{"date": day, "base": "EUR", "quote": quote, "rate": 1.5}
                          for day in ("2015-01-01", first)])

    monkeypatch.setattr(rates.urllib.request, "urlopen", urlopen)
    day_rates.update_history()
    assert len(urls) == 4  # two sources, two years
    assert urls[0].startswith("https://api.frankfurter.dev/v2/providers/ecb/rates?base=EUR&quotes=USD,")
    this_year = date(date.today().year, 1, 1)
    assert day_rates.rates_of_day(this_year) == {"USD": 1.5, "RSD": 1.5}

    urls.clear()
    offline[0] = True
    daily_jobs.run_due_jobs()  # does not raise
    history = [url for url in urls if "/v2/providers/" in url]
    assert len(history) == 1 and f"from={this_year + timedelta(days=1)}" in history[0]
    assert day_rates.rates_of_day(this_year) == {"USD": 1.5, "RSD": 1.5}


def test_unusable_rates_are_not_stored(monkeypatch):
    monkeypatch.setattr(rates.urllib.request, "urlopen", lambda *_a, **_k: _Response([
        {"date": "2026-01-15", "base": "EUR", "quote": "USD", "rate": 0},
        {"date": "2026-01-15", "base": "EUR", "quote": "XYZ", "rate": 2},
        {"date": "2026-01-15", "base": "EUR", "quote": "GBP", "rate": 0.9}]))
    assert rates.fetch_history("ecb", ("USD", "GBP"), JAN, JAN) == [
        {"day": "2026-01-15", "currency": "GBP", "rate": 0.9}]
