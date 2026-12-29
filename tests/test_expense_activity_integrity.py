from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

import db
import services.commands as commands
from auth import hash_password
from services.undo import execute_undo


def _user(suffix: str) -> int:
    username = f"expense_integrity_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


@pytest.fixture()
def test_user():
    db.init_db()
    user_id = _user("new-cases")
    yield user_id
    db.delete_user_account(user_id)


def test_expense_command_is_atomic_through_revision_failure(monkeypatch):
    db.init_db()
    user_id = _user("atomic")
    try:
        before_revision = db.get_data_revision(user_id)

        def fail_revision(*args, **kwargs):
            raise RuntimeError("revision failure")

        monkeypatch.setattr(db, "bump_data_revision", fail_revision)
        with pytest.raises(RuntimeError, match="revision failure"):
            commands.add_expense(
                user_id, description="Coffee", amount_eur=4.5,
                idempotency_key="activity-atomic-1",
            )

        assert db.get_expenses(user_id).empty
        assert db.get_data_revision(user_id) == before_revision
        with db.get_session() as session:
            assert not session.query(db.AuditLog).filter(
                db.AuditLog.user_id == user_id,
                db.AuditLog.table_name == "expenses",
            ).first()
            assert not session.query(db.MutationIdempotency).filter(
                db.MutationIdempotency.actor_id == user_id,
            ).first()
    finally:
        db.delete_user_account(user_id)


def test_revision_refreshes_loaded_user_and_replay_does_not_bump(test_user):
    before = db.get_data_revision(test_user)
    with db.get_session() as session:
        loaded = session.query(db.User).filter(db.User.id == test_user).first()
        assert loaded.data_revision == before
        revision = db.bump_data_revision(
            test_user, include_household=False, session=session)
        assert revision == before + 1
        assert loaded.data_revision == revision

    first = commands.add_expense(
        test_user, description="Replay coffee", amount_eur=4.5,
        idempotency_key="revision-replay-1")
    persisted = db.get_data_revision(test_user)
    replay = commands.add_expense(
        test_user, description="Replay coffee", amount_eur=4.5,
        idempotency_key="revision-replay-1")

    assert first.revision == persisted
    assert replay.revision == first.revision
    assert db.get_data_revision(test_user) == persisted


def test_expense_idempotency_replays_original_and_rejects_payload_mismatch():
    db.init_db()
    user_id = _user("idempotent")
    try:
        first = commands.add_expense(
            user_id, description="Coffee", amount_eur=4.5,
            idempotency_key="activity-create-1",
        )
        retry = commands.add_expense(
            user_id, description="Coffee", amount_eur=4.5,
            idempotency_key="activity-create-1",
        )

        assert retry.affected_ids == first.affected_ids
        assert retry.revision == first.revision
        assert retry.undo_token.token_id == first.undo_token.token_id
        assert len(db.get_expenses(user_id)) == 1

        with pytest.raises(commands.IdempotencyConflict, match="different payload"):
            commands.add_expense(
                user_id, description="Tea", amount_eur=4.5,
                idempotency_key="activity-create-1",
            )
    finally:
        db.delete_user_account(user_id)


def test_concurrent_same_expense_key_writes_once():
    db.init_db()
    user_id = _user("concurrent")
    try:
        before_revision = db.get_data_revision(user_id)

        def create():
            return commands.add_expense(
                user_id, description="Coffee", amount_eur=4.5,
                idempotency_key="activity-concurrent-1",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: create(), range(2)))

        assert {result.affected_ids for result in results} == {
            results[0].affected_ids,
        }
        assert len(db.get_expenses(user_id)) == 1
        assert db.get_data_revision(user_id) == before_revision + 1
        with db.get_session() as session:
            assert session.query(db.AuditLog).filter(
                db.AuditLog.user_id == user_id,
                db.AuditLog.action == "AGENT",
                db.AuditLog.table_name == "expenses",
            ).count() == 1
    finally:
        db.delete_user_account(user_id)


def test_expense_undo_is_single_use_and_rejects_stale_edit():
    db.init_db()
    user_id = _user("undo")
    try:
        created = commands.add_expense(
            user_id, description="Book", amount_eur=12.0, via="desktop",
        )
        expense_id = created.affected_ids[0]
        first_edit = commands.update_expense(
            user_id, expense_id, {"description": "Books"},
            via="desktop",
        )
        commands.update_expense(
            user_id, expense_id, {"description": "Newer books"}, via="desktop",
        )

        stale = execute_undo(first_edit.undo_token.token_id)
        assert not stale.ok and "changed" in stale.message.lower()
        assert db.get_expenses(user_id).iloc[0]["description"] == "Newer books"

        deleted = commands.delete_expense(user_id, expense_id, via="desktop")
        undone = execute_undo(deleted.undo_token.token_id)
        assert undone.ok and undone.changed
        replay = execute_undo(deleted.undo_token.token_id)
        assert not replay.ok and "already used" in replay.message.lower()
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize("field,value", [
    ("amount", -2.0),
    ("amount", 0.0),
    ("amount", float("nan")),
    ("amount", float("inf")),
    ("amount", 1_000_000.01),
    ("amount_eur", 0.0),
    ("amount_eur", float("nan")),
    ("amount_eur", float("inf")),
    ("amount_eur", 1_000_000.01),
])
def test_expense_command_rejects_invalid_supplied_money(test_user, field, value):
    values = {"amount": 4.0, "amount_eur": 4.0, "currency": "EUR"}
    values[field] = value
    with pytest.raises(commands.CommandError):
        commands.add_expense(test_user, description="bad money", **values)
    assert db.get_expenses(test_user).empty


def test_expense_command_rejects_unknown_currency_and_negative_usd_amount(test_user):
    with pytest.raises(commands.CommandError, match="amount"):
        commands.add_expense(test_user, description="bad currency",
                             amount=-2.0, amount_eur=3.0, currency="USD")
    with pytest.raises(commands.CommandError, match="currency"):
        commands.add_expense(test_user, description="bad currency",
                             amount=3.0, amount_eur=3.0, currency="XXX")
    assert db.get_expenses(test_user).empty


def test_expense_money_stays_canonical_for_create_and_partial_update(test_user):
    db.save_settings(test_user, {"currency_rates": {"USD": 1.1}})
    created = commands.add_expense(
        test_user, description="USD coffee", amount=11.0,
        amount_eur=10.0, currency="usd", date=date(2026, 9, 5))
    expense_id = created.affected_ids[0]

    with pytest.raises(commands.CommandError, match="amount"):
        commands.update_expense(test_user, expense_id, {"amount_eur": 9.0})
    with pytest.raises(commands.CommandError, match="match"):
        commands.update_expense(
            test_user, expense_id, {"amount": 11.0, "amount_eur": 9.0})

    with pytest.raises(commands.CommandError, match="match"):
        commands.add_expense(
            test_user, description="USD coffee", amount=11.0,
            amount_eur=9.0, currency="USD", date=date(2026, 9, 5),
            idempotency_key="money-contradiction")

    updated = commands.update_expense(
        test_user, expense_id, {"amount": 22.0})
    assert updated.changed
    row = db.get_expenses(test_user).set_index("id").loc[expense_id]
    assert row["amount"] == 22.0
    assert row["currency"] == "USD"
    assert row["amount_eur"] == 20.0

    with pytest.raises(commands.CommandError, match="amount"):
        commands.add_expense(test_user, description="missing original",
                             amount_eur=10.0, currency="USD")

    eur = commands.add_expense(test_user, description="EUR edit",
                               amount_eur=4.5, date=date(2026, 9, 5))
    commands.update_expense(test_user, eur.affected_ids[0],
                            {"amount_eur": 5.0})
    eur_row = db.get_expenses(test_user).set_index("id").loc[eur.affected_ids[0]]
    assert eur_row["amount"] == eur_row["amount_eur"] == 5.0


def test_non_eur_create_replay_ignores_changed_fx_but_new_requests_validate(
        test_user):
    db.save_settings(test_user, {"currency_rates": {"USD": 1.1}})
    first = commands.add_expense(
        test_user, description="USD retry", amount=11.0,
        amount_eur=10.0, currency="USD",
        idempotency_key="fx-replay-1")

    db.save_settings(test_user, {"currency_rates": {"USD": 2.0}})
    after_rate_change = db.get_data_revision(test_user)
    replay = commands.add_expense(
        test_user, description="USD retry", amount=11.0,
        amount_eur=10.0, currency="USD",
        idempotency_key="fx-replay-1")

    assert replay.affected_ids == first.affected_ids
    assert replay.revision == first.revision
    assert db.get_data_revision(test_user) == after_rate_change
    row = db.get_expenses(test_user).set_index("id").loc[first.affected_ids[0]]
    assert (row["amount"], row["currency"], row["amount_eur"]) == (
        11.0, "USD", 10.0)

    with pytest.raises(commands.IdempotencyConflict, match="different payload"):
        commands.add_expense(
            test_user, description="Different payload", amount=11.0,
            amount_eur=10.0, currency="USD",
            idempotency_key="fx-replay-1")
    with pytest.raises(commands.CommandError, match="match"):
        commands.add_expense(
            test_user, description="New USD", amount=11.0,
            amount_eur=10.0, currency="USD",
            idempotency_key="fx-new-1")


def test_non_eur_edit_undo_restores_exact_snapshot_after_fx_change(test_user):
    db.save_settings(test_user, {"currency_rates": {"USD": 1.1}})
    created = commands.add_expense(
        test_user, description="USD edit", amount=11.0,
        amount_eur=10.0, currency="USD", via="desktop")
    expense_id = created.affected_ids[0]
    edited = commands.update_expense(
        test_user, expense_id, {"amount": 22.0}, via="desktop")

    db.save_settings(test_user, {"currency_rates": {"USD": 2.0}})
    undone = execute_undo(edited.undo_token.token_id)
    assert undone.ok and undone.changed
    row = db.get_expenses(test_user).set_index("id").loc[expense_id]
    assert (row["amount"], row["currency"], row["amount_eur"]) == (
        11.0, "USD", 10.0)


def test_category_undo_restores_subcategory_cleared_by_category_change(test_user):
    created = commands.add_expense(
        test_user, description="Course", amount_eur=12.0,
        category="Entertainment", subcategory="Books & Courses",
        date=date(2026, 9, 5), via="desktop")
    expense_id = created.affected_ids[0]
    edited = commands.update_expense(
        test_user, expense_id, {"category": "Dining Out"}, via="desktop")

    changed = db.get_expenses(test_user).set_index("id").loc[expense_id]
    assert (changed["category"], changed["subcategory"]) == ("Dining Out", "")

    undone = execute_undo(edited.undo_token.token_id)
    assert undone.ok and undone.changed
    restored = db.get_expenses(test_user).set_index("id").loc[expense_id]
    assert (restored["category"], restored["subcategory"]) == (
        "Entertainment", "Books & Courses")


def test_omitted_date_idempotency_replays_original_date_across_midnight(
        test_user, monkeypatch):
    dates = iter((date(2026, 9, 5), date(2026, 9, 6)))
    monkeypatch.setattr(commands, "_as_date", lambda _value: next(dates))

    first = commands.add_expense(
        test_user, description="midnight coffee", amount_eur=4.5,
        date=None, idempotency_key="date-intent-omitted")
    retry = commands.add_expense(
        test_user, description="midnight coffee", amount_eur=4.5,
        date=None, idempotency_key="date-intent-omitted")

    assert retry.affected_ids == first.affected_ids
    assert len(db.get_expenses(test_user)) == 1
    assert db.get_expenses(test_user).iloc[0]["date"].date() == date(2026, 9, 5)

    monkeypatch.undo()
    commands.add_expense(
        test_user, description="explicit date", amount_eur=4.5,
        date=date(2026, 9, 5), idempotency_key="date-intent-explicit")
    with pytest.raises(commands.IdempotencyConflict):
        commands.add_expense(
            test_user, description="explicit date", amount_eur=4.5,
            date=date(2026, 9, 6), idempotency_key="date-intent-explicit")
