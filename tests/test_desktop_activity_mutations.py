from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.activity_mutations import register_activity_mutation_routes
from services.plan_commands import row_revision


def _user(suffix: str) -> int:
    username = f"activity_api_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    principal = lambda: {"user_id": user_id}
    register_activity_mutation_routes(app, principal)
    return TestClient(app)


def _rev(expense_id: str, **headers) -> dict:
    """Headers with the current revision of an expense."""
    with db.get_session() as session:
        revision = row_revision(session.get(db.Expense, expense_id))
    return {"If-Match": revision, **headers}


def test_activity_mutations_use_commands_and_support_undo():
    db.init_db()
    user_id = _user("lifecycle")
    try:
        with _client(user_id) as client:
            created = client.post("/api/web/v1/activity/expenses", json={
                "description": "Coffee", "amount_eur": 4.5,
                "category": "Dining out", "date": date(2026, 8, 30).isoformat(),
            })
            assert created.status_code == 200
            created_body = created.json()
            assert created_body["changed"] is True
            assert created_body["undo_token"]
            expense_id = created_body["affected_ids"][0]

            updated = client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"description": "Tea", "amount_eur": 5.0},
                headers=_rev(expense_id),
            )
            assert updated.status_code == 200
            assert updated.json()["changed"] is True

            deleted = client.delete(f"/api/web/v1/activity/expenses/{expense_id}",
                                    headers=_rev(expense_id))
            assert deleted.status_code == 200
            delete_body = deleted.json()
            assert delete_body["changed"] is True
            assert db.get_expenses(user_id).empty

            undone = client.post("/api/web/v1/activity/undo",
                                 json={"token_id": delete_body["undo_token"]})
            assert undone.status_code == 200
            assert undone.json()["changed"] is True
            restored = db.get_expenses(user_id)
            assert restored.iloc[0]["description"] == "Tea"
    finally:
        db.delete_user_account(user_id)


def test_activity_mutations_validate_payload_and_scope_undo():
    db.init_db()
    first, second = _user("first"), _user("second")
    try:
        with _client(first) as client:
            invalid = client.post("/api/web/v1/activity/expenses", json={
                "description": "bad", "amount_eur": 0,
            })
            created = client.post("/api/web/v1/activity/expenses", json={
                "description": "Private", "amount_eur": 9,
            })
            token = created.json()["undo_token"]
        assert invalid.status_code == 422
        with _client(second) as other_client:
            forbidden_undo = other_client.post(
                "/api/web/v1/activity/undo", json={"token_id": token},
            )
        assert forbidden_undo.status_code == 404
        assert not db.get_expenses(first).empty
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_real_desktop_app_requires_authentication_for_activity_mutations():
    from server.desktop.app import app

    with TestClient(app) as client:
        response = client.post("/api/web/v1/activity/expenses", json={
            "description": "Coffee", "amount_eur": 2,
        })
    assert response.status_code == 401


def test_activity_idempotency_replays_and_rejects_key_reuse():
    db.init_db()
    user_id = _user("idempotency")
    try:
        with _client(user_id) as client:
            headers = {"Idempotency-Key": "activity-create-1"}
            first = client.post("/api/web/v1/activity/expenses", headers=headers,
                                json={"description": "Coffee", "amount_eur": 4.5})
            retry = client.post("/api/web/v1/activity/expenses", headers=headers,
                                json={"description": "Coffee", "amount_eur": 4.5})
            mismatch = client.post("/api/web/v1/activity/expenses", headers=headers,
                                   json={"description": "Tea", "amount_eur": 4.5})
            deleted = client.delete(
                f"/api/web/v1/activity/expenses/{first.json()['affected_ids'][0]}",
                headers=_rev(first.json()["affected_ids"][0],
                             **{"Idempotency-Key": "activity-delete-1"}))
            undo_headers = {"Idempotency-Key": "activity-undo-1"}
            undone = client.post(
                "/api/web/v1/activity/undo", headers=undo_headers,
                json={"token_id": deleted.json()["undo_token"]})
            undone_retry = client.post(
                "/api/web/v1/activity/undo", headers=undo_headers,
                json={"token_id": deleted.json()["undo_token"]})
            used_again = client.post(
                "/api/web/v1/activity/undo",
                headers={"Idempotency-Key": "activity-undo-2"},
                json={"token_id": deleted.json()["undo_token"]})
        assert first.status_code == retry.status_code == 200
        assert retry.json() == first.json()
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert undone.status_code == undone_retry.status_code == 200
        assert undone_retry.json() == undone.json()
        assert used_again.status_code == 409
        assert used_again.json()["detail"]["code"] == "UNDO_USED"
        assert len(db.get_expenses(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


def test_activity_idempotency_key_stays_scoped_to_authenticated_actor():
    db.init_db()
    first, second = _user("key-owner"), _user("key-other")
    db.save_settings(first, {"currency_rates": {"USD": 1.1}})
    db.save_settings(second, {"currency_rates": {"USD": 1.1}})
    payload = {"description": "Private USD", "amount": 11.0,
               "amount_eur": 10.0, "currency": "USD"}
    try:
        with _client(first) as first_client:
            first_response = first_client.post(
                "/api/web/v1/activity/expenses",
                headers={"Idempotency-Key": "same-actor-key"},
                json=payload)
        with _client(second) as second_client:
            second_response = second_client.post(
                "/api/web/v1/activity/expenses",
                headers={"Idempotency-Key": "same-actor-key"},
                json=payload)

        assert first_response.status_code == second_response.status_code == 200
        assert (first_response.json()["affected_ids"]
                != second_response.json()["affected_ids"])
        assert len(db.get_expenses(first)) == len(db.get_expenses(second)) == 1
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_activity_undo_reports_stale_conflict():
    db.init_db()
    user_id = _user("stale")
    try:
        with _client(user_id) as client:
            created = client.post("/api/web/v1/activity/expenses", json={
                "description": "Coffee", "amount_eur": 4.5,
            }).json()
            expense_id = created["affected_ids"][0]
            edited = client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"description": "Tea"}, headers=_rev(expense_id),
            ).json()
            client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"description": "Newer tea"}, headers=_rev(expense_id),
            )
            stale = client.post("/api/web/v1/activity/undo",
                                json={"token_id": edited["undo_token"]})
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "UNDO_STALE"
        assert "changed" in stale.json()["detail"]["message"].lower()
        assert db.get_expenses(user_id).iloc[0]["description"] == "Newer tea"
    finally:
        db.delete_user_account(user_id)


def test_non_eur_edit_undo_replays_revision_after_fx_change():
    db.init_db()
    user_id = _user("fx-undo")
    db.save_settings(user_id, {"currency_rates": {"USD": 1.1}})
    try:
        with _client(user_id) as client:
            created = client.post(
                "/api/web/v1/activity/expenses",
                json={"description": "USD edit", "amount": 11.0,
                      "amount_eur": 10.0, "currency": "USD"},
            )
            expense_id = created.json()["affected_ids"][0]
            edited = client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"amount": 22.0}, headers=_rev(expense_id),
            )
            token_id = edited.json()["undo_token"]

        db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
        headers = {"Idempotency-Key": "fx-undo-1"}
        with _client(user_id) as client:
            undone = client.post(
                "/api/web/v1/activity/undo", headers=headers,
                json={"token_id": token_id})
            replay = client.post(
                "/api/web/v1/activity/undo", headers=headers,
                json={"token_id": token_id})

        assert undone.status_code == replay.status_code == 200
        assert replay.json() == undone.json()
        row = db.get_expenses(user_id).set_index("id").loc[expense_id]
        assert (row["amount"], row["currency"], row["amount_eur"]) == (
            11.0, "USD", 10.0)
        assert undone.json()["revision"] == db.get_data_revision(user_id)
    finally:
        db.delete_user_account(user_id)


def test_activity_api_rejects_money_mismatch_and_unknown_currency():
    db.init_db()
    user_id = _user("money-validation")
    db.save_settings(user_id, {"currency_rates": {"USD": 1.1}})
    try:
        with _client(user_id) as client:
            negative = client.post("/api/web/v1/activity/expenses", json={
                "description": "negative USD", "amount": -2.0,
                "amount_eur": 3.0, "currency": "USD"})
            unknown = client.post("/api/web/v1/activity/expenses", json={
                "description": "unknown currency", "amount": 3.0,
                "amount_eur": 3.0, "currency": "XXX"})
            mismatch = client.post("/api/web/v1/activity/expenses", json={
                "description": "mismatch", "amount": 11.0,
                "amount_eur": 9.0, "currency": "USD"})
            valid = client.post("/api/web/v1/activity/expenses", json={
                "description": "USD coffee", "amount": 11.0,
                "amount_eur": 10.0, "currency": "usd"})
            expense_id = valid.json()["affected_ids"][0]
            patch_mismatch = client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"amount_eur": 9.0}, headers=_rev(expense_id))
            patch_amount = client.patch(
                f"/api/web/v1/activity/expenses/{expense_id}",
                json={"amount": 22.0}, headers=_rev(expense_id))

        assert negative.status_code == 422
        assert unknown.status_code == 422
        assert mismatch.status_code == 422
        assert valid.status_code == 200
        assert patch_mismatch.status_code == 422
        assert patch_amount.status_code == 200
        row = db.get_expenses(user_id).set_index("id").loc[expense_id]
        assert row["amount"] == 22.0
        assert row["amount_eur"] == 20.0
    finally:
        db.delete_user_account(user_id)
