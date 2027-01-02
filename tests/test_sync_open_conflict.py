"""NJO-159: the PC changes an entry again while its conflict is open. "Keep mine"
never replaces values that the card on the phone did not show."""

from datetime import date, datetime, timedelta

import pytest

import api
import db
import market_data
from test_sync_cursor import _pc_expense, _pc_set, phone, user  # noqa: F401 (fixtures)

DAY = date(2026, 1, 10)
KINDS = {  # table: (model, values, a field that the phone and the PC change)
    "expenses": (db.Expense, {"date": DAY, "category": "Groceries", "amount": 5.0,
                              "amount_eur": 5.0}, "description"),
    "income": (db.Income, {"date": DAY, "actual": 5.0, "actual_eur": 5.0}, "source"),
    "savings": (db.Savings, {"date": DAY, "deposited": 5.0, "deposited_eur": 5.0}, "goal_name"),
    "savings_accounts": (db.SavingsAccount, {"amount": 5.0, "amount_eur": 5.0}, "goal_name"),
    "loans": (db.Loan, {"principal": 5.0, "principal_eur": 5.0}, "name"),
    "holdings": (db.Holding, {"cost_total": 5.0, "cost_eur": 5.0}, "symbol"),
}


@pytest.fixture(autouse=True)
def no_overlap(monkeypatch):
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))


def _open_conflict(user, phone, table="expenses"):
    """An entry that the phone and the PC changed. The card shows "PC"."""
    model, values, field = KINDS[table]
    rid = f"open-{table}"
    with db.get_session() as s:
        s.add(model(id=rid, user_id=user, currency="EUR", **values, **{field: "original"}))
    phone.sync()
    edit = {**phone.edit(rid, **{field: "phone"}), "table": table}
    _pc_set(model, rid, **{field: "PC"})
    assert phone.sync(edit)["conflicts"] == [{"id": rid, "table": table}]
    return rid


def _card(phone):
    """The one open conflict, as the phone gets it at the end of a sync."""
    [conflict] = phone.client.get("/api/v2/conflicts", headers=phone.headers).json()["conflicts"]
    return conflict


def _choose(phone, card, choice, new_app, *, idempotency_key=None):
    # An installed app from before NJO-159 sends no revision.
    headers = dict(phone.headers)
    if new_app:
        headers["If-Match"] = card["revision"]
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return phone.client.post(f"/api/v2/conflicts/{card['id']}/resolve",
                             headers=headers, json={"choice": choice})


def _value(table, rid):
    model, _values, field = KINDS[table]
    with db.get_session() as s:
        return getattr(s.get(model, rid), field)


both_apps = pytest.mark.parametrize("new_app", [True, False], ids=["new app", "old app"])


@both_apps
@pytest.mark.parametrize("table", KINDS)
def test_keep_mine_does_not_replace_a_change_that_the_card_did_not_show(user, phone, table, new_app):
    model, _values, field = KINDS[table]
    rid = _open_conflict(user, phone, table)
    card = _card(phone)
    assert card["server_value"][field] == "PC"
    _pc_set(model, rid, **{field: "PC again"})

    refused = _choose(phone, card, "device", new_app)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "CONFLICT_CHANGED"
    assert _value(table, rid) == "PC again"

    phone.sync()  # both apps get the open conflicts again with every sync
    card = _card(phone)
    assert card["server_value"][field] == "PC again"
    assert card["device_value"][field] == "phone"
    assert _choose(phone, card, "device", new_app).status_code == 200
    assert _value(table, rid) == "phone"
    assert _choose(phone, card, "device", new_app).json()["error"]["code"] == "CONFLICT_ALREADY_RESOLVED"


@both_apps
def test_a_choice_without_a_newer_change_is_not_refused(user, phone, new_app):
    rid = _open_conflict(user, phone)
    other = _pc_expense(user)
    db.update_expense(user, other, {"description": "another entry"})
    assert _choose(phone, _card(phone), "device", new_app).json()["applied"] is True
    assert _value("expenses", rid) == "phone"


@pytest.mark.parametrize("choice", ["device", "server"])
def test_conflict_choice_replays_without_a_second_write(user, phone, choice):
    rid = _open_conflict(user, phone)
    card = _card(phone)
    revision = db.get_data_revision(user)
    key = "same-choice"

    first = _choose(phone, card, choice, True, idempotency_key=key)
    assert first.status_code == 200, first.text
    assert first.json() == {"resolved": True, "applied": choice == "device", "choice": choice}
    retry = _choose(phone, card, choice, True, idempotency_key=key)
    assert retry.status_code == 200, retry.text
    assert retry.json() == first.json()
    other_choice = "server" if choice == "device" else "device"
    reused = _choose(phone, card, other_choice, True, idempotency_key=key)
    assert reused.status_code == 409, reused.text
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert db.get_data_revision(user) == revision + int(choice == "device")
    assert _value("expenses", rid) == ("phone" if choice == "device" else "PC")


def test_stale_conflict_choice_keeps_conflict_open_and_releases_key(user, phone):
    rid = _open_conflict(user, phone)
    card = _card(phone)
    _pc_set(db.Expense, rid, description="PC again")
    key = "rejected-choice"

    refused = _choose(phone, card, "device", True, idempotency_key=key)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "CONFLICT_CHANGED"
    assert _value("expenses", rid) == "PC again"

    retry = _choose(phone, _card(phone), "device", True, idempotency_key=key)
    assert retry.status_code == 200, retry.text
    assert _value("expenses", rid) == "phone"


def _refresh_price(monkeypatch, user, price):
    monkeypatch.setattr(market_data, "fetch_price", lambda _symbol: price)
    assert market_data.refresh_prices_if_due(user) == (1, True)


@both_apps
def test_a_price_refresh_does_not_refuse_keep_mine_of_a_holding(user, phone, monkeypatch, new_app):
    rid = _open_conflict(user, phone, "holdings")
    card = _card(phone)
    _refresh_price(monkeypatch, user, 7.5)
    assert _choose(phone, card, "device", new_app).status_code == 200
    with db.get_session() as s:
        row = s.get(db.Holding, rid)
        assert (row.symbol, row.last_price) == ("phone", 7.5)
        assert row.last_price_date is not None


@both_apps
def test_a_change_of_a_holding_after_a_price_refresh_is_still_refused(user, phone, monkeypatch, new_app):
    rid = _open_conflict(user, phone, "holdings")
    card = _card(phone)
    with db.get_session() as s:
        s.get(db.Holding, rid).quantity = 2.0
    _refresh_price(monkeypatch, user, 7.5)
    assert _choose(phone, card, "device", new_app).status_code == 409
    assert _value("holdings", rid) == "PC"


def test_keep_mine_with_a_price_is_refused_after_a_price_refresh(user, phone, monkeypatch):
    """Another client can send a price. It would replace the new one."""
    _open_conflict(user, phone, "holdings")
    with db.get_session() as s:
        s.query(db.SyncConflict).one().device_value = {"last_price": 1.0}
    card = _card(phone)
    _refresh_price(monkeypatch, user, 7.5)
    assert _choose(phone, card, "device", True).status_code == 409


@both_apps
@pytest.mark.parametrize("change", ["edit", "deletion"])
def test_keep_pc_gives_the_newest_version(user, phone, new_app, change):
    rid = _open_conflict(user, phone)
    card = _card(phone)
    if change == "edit":
        db.update_expense(user, rid, {"description": "PC again"})
    else:
        db.soft_delete_expense(user, rid)
    assert _choose(phone, card, "server", new_app).status_code == 200
    phone.sync()
    assert phone.rows[rid]["description"] == ("PC again" if change == "edit" else "PC")
    assert phone.rows[rid]["is_deleted"] is (change == "deletion")
    assert db.get_sync_conflicts(user) == []


@both_apps
def test_a_deletion_on_the_pc_while_the_card_is_open(user, phone, new_app):
    rid = _open_conflict(user, phone)
    card = _card(phone)
    db.soft_delete_expense(user, rid)
    assert _choose(phone, card, "device", new_app).status_code == 409
    phone.sync()
    assert phone.rows[rid]["is_deleted"] is True
    card = _card(phone)
    assert card["server_value"]["is_deleted"] is True  # the card says that it stays deleted
    assert _choose(phone, card, "device", new_app).status_code == 200
    with db.get_session() as s:
        assert s.get(db.Expense, rid).is_deleted is True


@both_apps
@pytest.mark.parametrize("table", KINDS)
def test_keep_mine_does_not_say_saved_when_the_entry_is_gone(user, phone, table, new_app):
    model, _values, field = KINDS[table]
    rid = _open_conflict(user, phone, table)
    with db.get_session() as s:
        s.delete(s.get(model, rid))
    card = _card(phone)
    assert card["server_value"]["is_deleted"] is True
    refused = _choose(phone, card, "device", new_app)
    assert refused.status_code == 422, refused.text
    assert "deleted there, so nothing was saved" in refused.json()["error"]["message"]
    assert _card(phone)["device_value"][field] == "phone"  # still there to read
    assert _choose(phone, card, "server", new_app).json() == {
        "resolved": True, "applied": False, "choice": "server"}
    assert db.get_sync_conflicts(user) == []


def test_keep_mine_does_not_say_saved_when_it_cannot_restore_a_deleted_entry(user, phone):
    """The phone sends a new entry again after a lost response, and the PC deleted it."""
    db.soft_delete_expense(user, rid := _pc_expense(user))
    sent = {"description": "phone", "is_deleted": False}
    phone.sync({**phone.edit(rid, **sent), "table": "expenses"})
    card = _card(phone)
    assert _choose(phone, card, "device", True).status_code == 422
    assert _card(phone)["device_value"] == sent
    assert _choose(phone, card, "server", True).status_code == 200


def test_keep_mine_shows_on_the_pc_at_once(user, phone):
    _open_conflict(user, phone)
    before = db.get_data_revision(user)
    assert _choose(phone, _card(phone), "device", True).status_code == 200
    assert db.get_data_revision(user) == before + 1


def test_a_second_phone_with_an_old_card_is_refused(user, phone):
    """Every phone of the user shows the conflict. The first choice changes the entry."""
    rid = _open_conflict(user, phone)
    db.add_sync_conflict(user, "expenses", rid, {"description": "second phone"}, {})
    cards = {c["device_value"]["description"]: c for c in phone.client.get(
        "/api/v2/conflicts", headers=phone.headers).json()["conflicts"]}
    assert _choose(phone, cards["phone"], "device", True).status_code == 200
    assert _choose(phone, cards["second phone"], "device", True).status_code == 409
    assert _value("expenses", rid) == "phone"


def test_a_wrong_revision_is_refused_and_a_quoted_one_is_accepted(user, phone):
    _open_conflict(user, phone)
    card = _card(phone)
    assert _choose(phone, {**card, "revision": "x"}, "device", True).status_code == 409
    assert _choose(phone, {**card, "revision": f'"{card["revision"]}"'}, "device", True).status_code == 200


def test_an_amount_without_a_currency_keeps_the_currency_of_the_conflict(user, phone):
    """20 stays 20 USD, also if the PC gives the entry another currency later."""
    db.save_settings(user, {"currency_rates": {"USD": 1.25, "RSD": 100}})
    with db.get_session() as s:
        s.add(db.Income(id="usd", user_id=user, date=DAY, source="Job", currency="USD",
                        actual=100.0, actual_eur=80.0))
    phone.sync()
    edit = {**phone.edit("usd", actual=20.0), "table": "income"}
    _pc_set(db.Income, "usd", notes="PC")
    phone.sync(edit)
    _pc_set(db.Income, "usd", currency="RSD", actual=8000.0, actual_eur=80.0)
    phone.sync()
    card = _card(phone)
    assert card["device_value"]["currency"] == "USD"
    assert card["server_value"]["currency"] == "RSD"
    assert _choose(phone, card, "device", True).status_code == 200
    with db.get_session() as s:
        row = s.get(db.Income, "usd")
        assert (row.actual, row.currency, row.actual_eur) == (20.0, "USD", 16.0)


def test_an_amount_without_a_currency_stays_in_euros_if_the_entry_had_none(user, phone):
    db.save_settings(user, {"currency_rates": {"RSD": 100}})
    with db.get_session() as s:
        s.add(db.Trip(id="trip", user_id=user, name="Rome", envelope_amount=100.0, envelope_eur=100.0))
    phone.sync()
    edit = {**phone.edit("trip", envelope_amount=20.0), "table": "trips"}
    _pc_set(db.Trip, "trip", destination="PC")
    phone.sync(edit)
    _pc_set(db.Trip, "trip", envelope_currency="RSD", envelope_amount=8000.0, envelope_eur=80.0)
    phone.sync()
    assert _choose(phone, _card(phone), "device", True).status_code == 200
    with db.get_session() as s:
        row = s.get(db.Trip, "trip")
        assert (row.envelope_amount, row.envelope_currency, row.envelope_eur) == (20.0, "EUR", 20.0)


def test_resolved_conflicts_keep_the_values_of_their_time(user, phone):
    rid = _open_conflict(user, phone)
    _choose(phone, _card(phone), "server", True)
    db.update_expense(user, rid, {"description": "later"})
    [old] = phone.client.get("/api/v2/conflicts?resolved=true", headers=phone.headers).json()["conflicts"]
    assert old["server_value"]["description"] == "PC"
