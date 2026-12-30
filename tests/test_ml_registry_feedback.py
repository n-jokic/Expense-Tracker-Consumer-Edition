from datetime import datetime, timezone, date

import pytest

import db
from db import (
    init_db, create_user, delete_user_account, add_expense, update_expense,
    list_ml_models, save_ml_model, activate_ml_model,
    record_ml_feedback, get_ml_feedback, username_exists,
    get_user_by_username,
)
from auth import hash_password
from forecasting import clear_categorizers, suggest_category, train_candidate
from ml.registry import ModelInfo, activate_model, get_registered


@pytest.fixture()
def test_user():
    init_db()
    username = "ml_registry_test_user"
    email = "ml_registry_test@example.com"
    if username_exists(username):
        delete_user_account(get_user_by_username(username)["id"])
    uid = create_user(username, email, hash_password("test1234"), "ML Registry Tester")
    yield uid
    delete_user_account(uid)


def test_model_registry_is_per_user_and_requires_explicit_activation(test_user):
    info = ModelInfo("categorizer", 0, 3, datetime.now(timezone.utc), "abc", {"f1": .9})
    saved = save_ml_model(test_user, info)
    assert saved.version == 1
    assert list_ml_models(test_user)[0].version == 1
    assert activate_ml_model(test_user, "categorizer", 1).version == 1


def _groceries_and_streams(user, n=6):
    for i in range(n):
        for text, category in ((f"lidl market {i}", "Groceries"), (f"netflix {i}", "Entertainment")):
            db.add_expense(user, {
                "date": date(2026, 1, 1 + i), "description": text, "category": category,
                "subcategory": "", "amount": 5.0, "currency": "EUR", "amount_eur": 5.0})


def _suggest(user, text="lidl market 1"):
    return suggest_category(db.get_expenses(user), text, user_id=user)


def test_active_model_serves_until_the_user_switches(test_user):
    """NJO-62: new, edited and deleted expenses make a candidate, but the
    activated version keeps giving the same suggestions."""
    _groceries_and_streams(test_user)
    train_candidate(test_user)
    assert _suggest(test_user) == (None, 0.0)          # only a candidate
    activate_model("expense_categorizer", 1, user_id=test_user)
    before = _suggest(test_user)
    assert before[0] == "Groceries"

    expenses = db.get_expenses(test_user)
    for expense_id in expenses[expenses["category"] == "Groceries"]["id"]:
        db.update_expense(test_user, expense_id, {"category": "Transport"})
    assert _suggest(test_user) == before
    clear_categorizers()                               # the app was restarted
    assert _suggest(test_user) == before
    train_candidate(test_user)
    assert _suggest(test_user) == before
    assert [m.version for m in get_registered("expense_categorizer", test_user)] == [1, 2]

    # Too few rows are left to train a candidate.
    for expense_id in expenses["id"][:8]:
        db.soft_delete_expense(test_user, expense_id)
    train_candidate(test_user)
    assert _suggest(test_user) == before

    activate_model("expense_categorizer", 2, user_id=test_user)
    assert _suggest(test_user)[0] == "Transport"
    db.deactivate_ml_model(test_user, "expense_categorizer")
    assert _suggest(test_user) == (None, 0.0)


def test_version_from_before_the_stored_rows_gets_them_while_the_data_matches(test_user):
    _groceries_and_streams(test_user)
    train_candidate(test_user)
    with db.get_session() as s:
        s.query(db.MlModel).filter_by(user_id=test_user).update({"training_rows": None})
    activate_model("expense_categorizer", 1, user_id=test_user)
    clear_categorizers()
    before = _suggest(test_user)                       # trained on the matching expenses
    train_candidate(test_user)
    _groceries_and_streams(test_user, 1)
    clear_categorizers()
    assert before[0] == "Groceries" and _suggest(test_user) == before


def test_old_candidates_and_their_rows_are_removed_but_not_the_active(test_user):
    _groceries_and_streams(test_user)
    train_candidate(test_user)
    activate_model("expense_categorizer", 1, user_id=test_user)
    for _ in range(6):
        _groceries_and_streams(test_user, 1)
        train_candidate(test_user)
        assert _suggest(test_user)[0] == "Groceries"
    models = get_registered("expense_categorizer", test_user)
    assert [m.version for m in models] == [1, 4, 5, 6, 7]
    assert {m.revision for m in models} == {1}         # only the activation counts


def test_version_from_before_the_new_test_keeps_its_threshold(test_user):
    """NJO-141: an old version has no `test_rows` and is not tested again."""
    _groceries_and_streams(test_user)
    train_candidate(test_user)
    with db.get_session() as s:
        s.query(db.MlModel).filter_by(user_id=test_user).update(
            {"metrics": {"accuracy": 0.0, "auto_threshold": 0.5}})
    activate_model("expense_categorizer", 1, user_id=test_user)
    assert _suggest(test_user)[0] == "Groceries"
    assert get_registered("expense_categorizer", test_user)[0].metrics == {
        "accuracy": 0.0, "auto_threshold": 0.5}


def test_ml_feedback_is_append_only_and_canonicalized(test_user):
    eid = add_expense(test_user, {
        "date": date.today(), "category": "Dining Out", "description": "MCDONALD'S 553",
        "amount": 5, "amount_eur": 5, "suggest_source": "classifier",
        "suggest_confidence": .98, "suggest_model_version": 1,
        "suggest_category": "Groceries",
    })
    rows = get_ml_feedback(test_user)
    assert rows and rows[0]["merchant_canonical"] == "mcdonalds"
    assert rows[0]["selected_category"] == "Dining Out"
    update_expense(test_user, eid, {"category": "Groceries"})
    assert len(get_ml_feedback(test_user)) == 2


def test_record_ml_feedback_rejects_mutation_payload(test_user):
    record_ml_feedback(test_user, {"raw_description": "Lidl", "predicted_category": "Groceries"})
    assert get_ml_feedback(test_user)[0]["raw_description"] == "Lidl"


def test_account_deletion_removes_ml_records(test_user):
    info = ModelInfo("categorizer", 0, 3, datetime.now(timezone.utc), "abc", {"f1": .9})
    save_ml_model(test_user, info)
    record_ml_feedback(test_user, {"raw_description": "Lidl", "predicted_category": "Groceries"})

    assert delete_user_account(test_user) is True
    assert list_ml_models(test_user) == []
    assert get_ml_feedback(test_user) == []
