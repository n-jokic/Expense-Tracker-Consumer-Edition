from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.plan import register_plan_routes


def _user(suffix: str) -> int:
    username = f"plan_api_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    register_plan_routes(app, lambda: {"user_id": user_id})
    return TestClient(app)


def test_plan_is_empty_and_typed():
    db.init_db()
    user_id = _user("empty")
    try:
        with _client(user_id) as client:
            response = client.get("/api/web/v1/plan",
                                  params={"period": "2026-08"})
        assert response.status_code == 200
        body = response.json()
        assert body["period"] == {
            "start": "2026-08-01", "end_exclusive": "2026-09-01",
        }
        assert body["budgets"] == []
        assert body["savings_goals"] == []
        assert body["recurring"] == []
        assert body["big_purchases"] == []
        assert body["debt"]["active_loan_count"] == 0
    finally:
        db.delete_user_account(user_id)


def test_plan_combines_user_scoped_budget_savings_and_recurring_data():
    db.init_db()
    first, second = _user("first"), _user("second")
    try:
        db.add_budget(first, {
            "year": 2026, "month": 8, "category": "Food",
            "subcategory": "", "budgeted_eur": 100,
        })
        db.add_expense(first, {
            "date": date(2026, 8, 20), "category": "Food",
            "description": "Lunch", "amount_eur": 25,
        })
        db.add_expense(second, {
            "date": date(2026, 8, 20), "category": "Food",
            "description": "Other user", "amount_eur": 90,
        })
        db.add_savings(first, {
            "date": date(2026, 8, 1), "goal_name": "Emergency",
            "target_eur": 500, "deposited_eur": 150, "interest_rate": 2.0,
        })
        db.add_recurring(first, {
            "category": "Bills", "subcategory": "", "description": "Internet",
            "amount_eur": 30, "active": True,
        })

        with _client(first) as client:
            response = client.get("/api/web/v1/plan",
                                  params={"period": "2026-08"})

        assert response.status_code == 200
        body = response.json()
        assert body["budget_total_eur"] == 100.0
        assert body["budget_spent_eur"] == 25.0
        assert body["budgets"][0]["actual_eur"] == 25.0
        assert body["savings_goals"][0]["goal_name"] == "Emergency"
        assert body["savings_goals"][0]["progress"] == 0.3
        assert body["recurring_monthly_total_eur"] == 30.0
        assert body["recurring"][0]["description"] == "Internet"
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_plan_rejects_invalid_period_and_limit():
    db.init_db()
    user_id = _user("bad_query")
    try:
        with _client(user_id) as client:
            bad_period = client.get("/api/web/v1/plan",
                                    params={"period": "not-a-month"})
            bad_limit = client.get("/api/web/v1/plan", params={"limit": 0})
        assert bad_period.status_code == 422
        assert bad_limit.status_code == 422
    finally:
        db.delete_user_account(user_id)
