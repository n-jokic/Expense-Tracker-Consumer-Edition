"""NJO-33: deleting an income can also undo the deposits and loan payments
that auto-allocation made from it. The default keeps them."""

import pytest

import db
import services.commands as commands
from services.finance_queries import unallocated_funds_eur
from tests.test_desktop_income import (  # noqa: F401 (fixtures)
    BASE, _client, _code, _field, _headers, _legacy_page, _log, _rules, _seed,
    _state, client, legacy_user, user)


def _split_income(client, user, **rules):
    """Log 1000 EUR that is split 20% to the goal and 10% to the loan."""
    loan_id = _seed(user)
    _rules(user, loan_id, **rules)
    before = _state(user)
    assert _log(client, income_type="Freelance", amount=1000.0).status_code == 200
    return loan_id, before, client.get(BASE).json()["entries"][0]


def _delete(client, entry, undo=None):
    return client.delete(
        f"{BASE}/entries/{entry['id']}", headers=_headers(revision=entry["revision"]),
        params={} if undo is None else {"undo_allocations": undo})


def _money(state):
    return {k: state[k] for k in ("cash", "income", "savings", "goals", "expenses")}


def test_list_names_what_was_made_from_the_income(client, user):
    _, _, entry = _split_income(client, user)
    assert entry["allocations"] == [
        {"type": "goal", "name": "Holiday", "amount_eur": 200.0},
        {"type": "loan", "name": "Car early repayment", "amount_eur": 100.0}]


def test_delete_keeps_them_by_default(client, user):
    _, before, entry = _split_income(client, user)
    assert _delete(client, entry).status_code == 200
    after = _state(user)
    assert after["cash"] == before["cash"] - 300.0
    assert after["savings"] == [200.0, 200.0] and after["expenses"] == [100.0]


def test_delete_with_undo_restores_every_balance(client, user):
    _, before, entry = _split_income(client, user)
    response = _delete(client, entry, undo=True)
    assert response.status_code == 200, response.text
    assert response.json()["message"].endswith("undone: 2.")
    assert _money(_state(user)) == _money(before)

    # Restoring brings back the income only, and nothing is undone twice.
    deleted = client.get(BASE).json()["deleted"][0]
    client.post(f"{BASE}/entries/{entry['id']}/restore",
                headers=_headers(revision=deleted["revision"]))
    entry = client.get(BASE).json()["entries"][0]
    assert entry["allocations"] == []
    assert _state(user)["cash"] == before["cash"] + 1000.0
    assert _delete(client, entry, undo=True).status_code == 200
    assert _money(_state(user)) == _money(before)


def test_undo_touches_only_the_deleted_income(client, user):
    _, _, first = _split_income(client, user)
    before = _state(user)
    _log(client, income_type="Freelance", amount=500.0)
    second = next(e for e in client.get(BASE).json()["entries"]
                  if e["id"] != first["id"])
    assert _delete(client, second, undo=True).status_code == 200
    assert _money(_state(user)) == _money(before)


def test_undo_is_refused_when_the_goal_no_longer_holds_the_money(client, user):
    _, _, entry = _split_income(client, user)
    commands.withdraw_from_goal(user, "Holiday", 300.0)
    before = _state(user)
    refused = _delete(client, entry, undo=True)
    assert (refused.status_code, _code(refused)) == (422, "MUTATION_REJECTED")
    assert _state(user) == before
    assert _delete(client, entry, undo=False).status_code == 200


def test_undo_reopens_a_loan_that_the_payment_paid_off(client, user):
    db.add_income(user, {"date": None, "actual": 9000.0, "actual_eur": 9000.0})
    loan_id = _seed(user)
    _rules(user, loan_id, goal_pct=1.0, loan_pct=99.0)
    assert _log(client, income_type="Freelance", amount=9000.0).status_code == 200
    loans = db.get_loans(user).set_index("id")
    assert loans.loc[loan_id, "status"] == "paid_off"
    entry = client.get(BASE).json()["entries"][0]
    assert _delete(client, entry, undo=True).status_code == 200
    assert db.get_loans(user).set_index("id").loc[loan_id, "status"] == "active"


@pytest.mark.parametrize("undo", [False, True])
def test_legacy_page_matches_the_desktop(user, legacy_user, undo):
    entries = {}
    for uid in (user, legacy_user):
        with _client(uid) as c:
            entries[uid] = _split_income(c, uid)[2]
    at = _legacy_page(legacy_user)
    # The opening income is also listed; the newest entry comes first.
    box = _field(at.checkbox, "Also undo the 2")
    assert box.value is False
    if undo:
        box.check()
    _field(at.button, "Move to trash").click()
    at.run()
    assert not at.exception
    with _client(user) as c:
        assert _delete(c, entries[user], undo=undo).status_code == 200
    assert _state(user) == _state(legacy_user)


def test_income_logged_on_the_legacy_page_is_linked(legacy_user):
    _rules(legacy_user, _seed(legacy_user))
    at = _legacy_page(legacy_user)
    at.selectbox(key="inc_type").set_value("Freelance")
    at.run()
    _field(at.number_input, "Actual (").set_value(1000.0)
    _field(at.button, "Save income").click()
    at.run()
    with _client(legacy_user) as c:
        entry = c.get(BASE).json()["entries"][0]
        assert len(entry["allocations"]) == 2
        assert _delete(c, entry, undo=True).status_code == 200
    assert unallocated_funds_eur(legacy_user) == 5800.0
