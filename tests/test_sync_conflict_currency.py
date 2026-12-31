"""NJO-160 — "Keep mine" gives a sent amount the same currency and EUR value as
an edit without a conflict, for every synced kind that holds money."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import api
import db
from auth import hash_password
from services.portfolio_commands import record_portfolio_buy, sell_holding_units
from sync_core import _DERIVED_PAIRS, SYNC_MODELS

DAY = date(2026, 1, 10)
# table: (other values of the row, amount, value in EUR, currency, a change on the PC)
KINDS = {
    "expenses": ({"date": DAY, "category": "Groceries", "description": "Tea"},
                 "amount", "amount_eur", "currency", {"notes": "PC"}),
    "income": ({"date": DAY, "source": "Job", "rate": 5.0, "budgeted": 50.0,
                "budgeted_eur": 40.0},
               "actual", "actual_eur", "currency", {"notes": "PC"}),
    "savings": ({"date": DAY, "goal_name": "Car"},
                "deposited", "deposited_eur", "currency", {"notes": "PC"}),
    "savings_accounts": ({"goal_name": "Car", "name": "Bank"},
                         "amount", "amount_eur", "currency", {"notes": "PC"}),
    "loans": ({"name": "Flat", "early_repayment_surcharge_type": "fixed",
               "early_repayment_surcharge_value": 5.0},
              "principal", "principal_eur", "currency", {"notes": "PC"}),
    "holdings": ({"symbol": "VT", "quantity": 1.0},
                 "cost_total", "cost_eur", "currency", {"name": "PC"}),
    "trips": ({"name": "Rome"}, "envelope_amount", "envelope_eur",
              "envelope_currency", {"destination": "PC"}),
}
every_kind = pytest.mark.parametrize("table", KINDS)


def test_every_kind_with_money_that_can_conflict_is_covered():
    # A recurring template has no updated_at, so a new amount never conflicts.
    assert KINDS.keys() == {table for table in _DERIVED_PAIRS
                            if hasattr(SYNC_MODELS[table], "updated_at")}


@pytest.fixture()
def phone():
    """(user id, sync function, "Keep mine" function) for a paired phone."""
    db.init_db()
    if db.username_exists("keep_mine"):
        db.delete_user_account(db.get_user_by_username("keep_mine")["id"])
    uid = db.create_user("keep_mine", "keep_mine@example.com",
                         hash_password("test1234"), "keep_mine")
    db.save_settings(uid, {"currency_rates": {"USD": 1.25, "RSD": 100}})
    _device, code = db.create_pairing_device(uid)
    headers = {"Authorization": f"Bearer {db.complete_pairing(code, 'Phone')}"}
    with TestClient(api.app) as client:
        def sync(since, *changes):
            res = client.post("/api/v2/sync", headers=headers, json={
                "since": since, "schema_version": 4, "changes": list(changes)})
            assert res.status_code == 200 and not res.json()["failed"], res.text
            return res.json()

        def keep_mine():
            [conflict] = db.get_sync_conflicts(uid)
            res = client.post(f"/api/v2/conflicts/{conflict['id']}/resolve",
                              headers=headers, json={"choice": "device"})
            assert res.status_code == 200 and res.json()["applied"], res.text
        yield uid, sync, keep_mine
    db.delete_user_account(uid)


def _add(uid, table, rid):
    values, amount, eur, currency, _pc = KINDS[table]
    with db.get_session() as s:
        s.add(SYNC_MODELS[table](id=rid, user_id=uid, **{
            **values, amount: 100.0, eur: 80.0, currency: "USD"}))


def _row(table, rid):
    with db.get_session() as s:
        obj = s.get(SYNC_MODELS[table], rid)
        return {c.name: getattr(obj, c.name) for c in obj.__table__.columns
                if c.name not in ("id", "created_at", "updated_at", "revision")}


def _after(phone, table, fields, conflict):
    """The row after the phone's edit of ``fields``, with or without a conflict."""
    uid, sync, keep_mine = phone
    rid = f"{table}-{conflict}"
    _add(uid, table, rid)
    cursor = sync(None)["cursor"]
    pc_change = KINDS[table][4]

    def change_on_pc():
        with db.get_session() as s:
            for name, value in pc_change.items():
                setattr(s.get(SYNC_MODELS[table], rid), name, value)
    if conflict:
        change_on_pc()
    body = sync(cursor, {"table": table, "id": rid, "fields": fields})
    assert body["conflicts"] == ([{"id": rid, "table": table}] if conflict else [])
    if conflict:
        assert _row(table, rid)[KINDS[table][1]] == 100
        keep_mine()
    else:
        change_on_pc()
    return _row(table, rid)


@every_kind
def test_keep_mine_with_only_a_new_amount_keeps_the_currency(phone, table):
    _values, amount, eur, currency, pc_change = KINDS[table]
    row = _after(phone, table, {amount: 20}, conflict=True)
    assert (row[amount], row[currency], row[eur]) == (20, "USD", 16)
    assert row.items() >= pc_change.items()
    assert row == _after(phone, table, {amount: 20}, conflict=False)


@every_kind
def test_keep_mine_with_a_new_currency_takes_it(phone, table):
    _values, amount, eur, currency, _pc = KINDS[table]
    fields = {amount: 2000, currency: "RSD"}
    row = _after(phone, table, fields, conflict=True)
    assert (row[amount], row[currency], row[eur]) == (2000, "RSD", 20)
    # The amounts that the phone did not send keep their value: 1 USD is 80 RSD.
    if table == "income":
        assert (row["budgeted"], row["budgeted_eur"], row["rate"]) == (4000, 40, 400)
    if table == "loans":
        assert row["early_repayment_surcharge_value"] == 400
    assert row == _after(phone, table, fields, conflict=False)


@pytest.mark.parametrize("table, eur", [("income", 10), ("expenses", 5)])
def test_keep_mine_uses_the_rate_of_today_or_of_the_day_of_an_expense(phone, table, eur):
    uid, sync, keep_mine = phone
    _add(uid, table, "rate-1")
    sync(None, {"table": table, "id": "rate-1", "base": "2020-01-01T00:00:00",
                "fields": {KINDS[table][1]: 20}})
    db.save_settings(uid, {"currency_rates": {"USD": 2}})
    with db.get_session() as s:
        s.add(db.DailyRate(day=DAY, currency="USD", rate=4))
    try:
        keep_mine()
    finally:
        with db.get_session() as s:
            s.query(db.DailyRate).delete()
    assert _row(table, "rate-1")[KINDS[table][2]] == eur


@pytest.mark.parametrize("conflict", [True, False])
def test_an_envelope_with_a_null_currency_is_in_euros(phone, conflict):
    row = _after(phone, "trips", {"envelope_amount": 20, "envelope_currency": None}, conflict)
    assert (row["envelope_amount"], row["envelope_currency"], row["envelope_eur"]) == (20, None, 20)


@pytest.mark.parametrize("conflict", [True, False])
def test_a_removed_envelope_has_no_value(phone, conflict):
    row = _after(phone, "trips", {"envelope_amount": None, "envelope_currency": None,
                                  "envelope_eur": 0}, conflict)
    assert (row["envelope_amount"], row["envelope_currency"], row["envelope_eur"]) == (None, None, 0)


# ── NJO-165: a change of only the currency ───────────────────────────────────

@every_kind
@pytest.mark.parametrize("conflict", [True, False])
def test_only_a_new_currency_keeps_the_amount_and_gives_it_a_new_value(phone, table, conflict):
    """As on the desktop pages: 100 USD becomes 100 RSD, which is 1 EUR."""
    _values, amount, eur, currency, _pc = KINDS[table]
    row = _after(phone, table, {currency: "RSD"}, conflict)
    assert (row[amount], row[currency], row[eur]) == (100, "RSD", 1)
    if table == "income":
        assert (row["budgeted"], row["budgeted_eur"], row["rate"]) == (50, 0.5, 5)
    if table == "loans":
        assert row["early_repayment_surcharge_value"] == 5


def test_only_a_new_currency_of_a_recurring_template(phone):
    uid, sync, _keep_mine = phone
    with db.get_session() as s:
        s.add(db.Recurring(id="rec", user_id=uid, category="Groceries", description="Tea",
                           amount=100.0, amount_eur=80.0, currency="USD"))
    sync(None, {"table": "recurring", "id": "rec", "fields": {"currency": "RSD"}})
    row = _row("recurring", "rec")
    assert (row["amount"], row["currency"], row["amount_eur"]) == (100, "RSD", 1)


def test_an_envelope_that_gets_no_currency_is_in_euros(phone):
    row = _after(phone, "trips", {"envelope_currency": None}, conflict=False)
    assert (row["envelope_amount"], row["envelope_currency"], row["envelope_eur"]) == (100, None, 100)


@every_kind
def test_the_same_currency_again_keeps_the_stored_value(phone, table):
    """The rate changed since the entry was saved, but the entry did not."""
    _values, _amount, eur, currency, _pc = KINDS[table]
    db.save_settings(phone[0], {"currency_rates": {"USD": 2}})
    row = _after(phone, table, {currency: "USD"}, conflict=False)
    assert (row[currency], row[eur]) == ("USD", 80)


@pytest.mark.parametrize("table, fields, kept, eur", [
    ("income", {"budgeted": 4000}, {"actual": 8000, "rate": 400}, "actual_eur"),
    ("loans", {"early_repayment_surcharge_value": 400}, {"principal": 8000}, "principal_eur")])
def test_an_amount_that_was_not_sent_keeps_its_value_in_the_new_currency(phone, table, fields, kept, eur):
    row = _after(phone, table, {**fields, "currency": "RSD"}, conflict=False)
    assert row.items() >= {**fields, **kept, "currency": "RSD", eur: 80}.items()


@pytest.mark.parametrize("table", ["income", "savings"])
def test_a_conflict_of_only_a_new_currency_holds_no_calculated_value(phone, table):
    """The card on the phone lists what the phone sent."""
    uid, sync, _keep_mine = phone
    _add(uid, table, "s-1")
    sync(None, {"table": table, "id": "s-1", "base": "2020-01-01T00:00:00",
                "fields": {"currency": "RSD"}})
    [conflict] = db.get_sync_conflicts(uid)
    assert conflict["device_value"] == {"currency": "RSD"}


# ── NJO-174: amounts that the phone did not send ─────────────────────────────

@pytest.mark.parametrize("table, name, unsent", [
    ("income", "actual", "budgeted"), ("income", "actual", "rate"),
    ("loans", "principal", "early_repayment_surcharge_value")])
def test_keep_mine_does_not_bring_back_an_amount_that_the_phone_did_not_send(
        phone, table, name, unsent):
    """The phone edits an entry in USD in euros. The card does not list the other amounts."""
    uid, sync, keep_mine = phone
    _add(uid, table, "old")
    change = {"table": table, "id": "old", "base": "2020-01-01T00:00:00",
              "fields": {name: 70, f"{name}_eur": 70, "currency": "EUR"}}
    assert sync(None, change)["conflicts"]
    [conflict] = db.get_sync_conflicts(uid)
    with db.get_session() as s:
        setattr(s.get(SYNC_MODELS[table], "old"), unsent, 90.0)
    sync(None)  # the phone gets the new version of the PC for its card
    keep_mine()
    row = _row(table, "old")
    assert (row[name], row["currency"], row[unsent]) == (70, "EUR", 72)  # 90 USD
    assert conflict["device_value"] == change["fields"]


def test_a_rate_change_gives_no_second_conflict_for_a_repeated_edit(phone):
    uid, sync, _keep_mine = phone
    _add(uid, "income", "again")
    change = {"table": "income", "id": "again", "base": "2020-01-01T00:00:00",
              "fields": {"actual": 70, "actual_eur": 70, "currency": "EUR"}}
    sync(None, change)
    db.save_settings(uid, {"currency_rates": {"USD": 2}})
    assert sync(None, change)["conflicts"]
    assert len(db.get_sync_conflicts(uid)) == 1


def test_a_conflict_from_an_older_pc_version_is_not_recorded_again(phone):
    uid, sync, _keep_mine = phone
    _add(uid, "income", "older")
    fields = {"actual": 70, "actual_eur": 70, "currency": "EUR"}
    db.add_sync_conflict(uid, "income", "older", {
        **fields, "budgeted": 40.0, "budgeted_eur": 40.0, "rate": 4.0}, {})
    assert sync(None, {"table": "income", "id": "older", "fields": fields})["conflicts"]
    assert len(db.get_sync_conflicts(uid)) == 1


@pytest.mark.parametrize("change,first,rest", [
    ({"cost_total": 2000.0}, 640.0, 960.0),
    ({"currency": "RSD"}, 4.0, 6.0),  # 1,000 RSD instead of 1,000 USD
    ({"quantity": 20.0}, 160.0, 640.0),
    ({"cost_total": 1000.0, "quantity": 10.0, "currency": "USD"}, 320.0, 480.0),  # no change
], ids=["cost", "currency", "quantity", "the same values"])
@pytest.mark.parametrize("conflict", [False, True], ids=["accepted", "keep mine"])
def test_a_sale_uses_the_synced_cost_of_a_holding(phone, change, first, rest, conflict):
    """NJO-180: the saved buys kept the old cost, and a sale uses them."""
    uid, sync, keep_mine = phone
    for units, day in ((4.0, date(2026, 1, 5)), (6.0, date(2026, 1, 6))):
        _tx, rid, _lot = record_portfolio_buy(
            uid, symbol="VT", quantity=units, price=100.0, currency="USD", fx_rate=1.25,
            trade_date=day).affected_ids
    since = sync(None)["cursor"]
    if change.get("quantity") == 10.0:  # the same values: a new rate changes nothing
        db.save_settings(uid, {"currency_rates": {"USD": 2.0}})
    if conflict:
        db.update_holding(uid, rid, {"name": "PC"})
    sync(since, {"table": "holdings", "id": rid, "fields": change, "base": since})
    if conflict:
        if db.get_sync_conflicts(uid):
            keep_mine()
        assert db.get_holdings(uid).iloc[0]["name"] == "PC"
    for units, basis in ((4.0, first), (None, rest)):
        [holding] = db.get_holdings(uid).to_dict("records")
        lots = db.get_holding_lots(uid, rid)
        for name in ("quantity", "cost_total", "cost_eur"):
            assert lots[name].sum() == pytest.approx(holding[name])
        sell_holding_units(uid, rid, units or holding["quantity"], 100.0,
                           sell_date=date(2026, 2, 1), tax_rate=0.0)
        assert db.get_portfolio_transactions(uid)["basis_eur"].iloc[-1] == pytest.approx(basis)
