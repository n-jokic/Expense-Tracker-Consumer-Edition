"""The signed-in desktop client behind the ``desktop`` fixture (conftest.py)."""

from contextlib import contextmanager
from datetime import date
from urllib.parse import unquote

from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore
from services.budget_commands import (NEW_BUDGET, budget_revision,
                                      overall_budget_revision)
from services.plan_commands import row_revision
from services.savings_edit_commands import _live_rows, goal_revision

API = "/api/web/v1"


class Desktop:
    def __init__(self, client: TestClient, user_id: int, csrf: str):
        self.client, self.user_id, self.csrf = client, user_id, csrf

    def get(self, path):
        response = self.client.get(API + path)
        assert response.status_code == 200, response.text
        return response.json()

    def send(self, method, path, body=None, *, rev=None, key=None):
        headers = {"X-CSRF-Token": self.csrf}
        if rev is not None:
            headers["If-Match"] = rev
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.request(method, API + path, json=body, headers=headers)

    def post(self, path, body=None, **kwargs):
        return self.send("POST", path, body, **kwargs)

    def expense(self, category="Groceries", **fields):
        return db.add_expense(self.user_id, {
            "date": date(2026, 1, 5), "category": category, "subcategory": "",
            "description": "Shop", "amount": 5.0, "currency": "EUR",
            "amount_eur": 5.0, **fields})


class FreshPageClient(TestClient):
    """Sends the current revision with the nine budget and savings actions,
    like a page that was just loaded. For tests of the action itself; the
    check has its own tests in test_plan_revision_check.py."""

    def __init__(self, app, user_id: int):
        super().__init__(app)
        self.user_id = user_id

    def request(self, method, url, **kwargs):
        revision = self._revision(method, str(url), kwargs.get("json") or {})
        if revision is not None:
            kwargs["headers"] = {"If-Match": revision,
                                 **(kwargs.get("headers") or {})}
        return super().request(method, url, **kwargs)

    def _revision(self, method, url, body):
        path = url.removeprefix(f"{API}/plan/").split("?")[0].split("/")
        row_id = unquote(path[-2]) if len(path) > 2 else None
        with db.get_session() as session:
            def find(model, **where):
                return session.query(model).filter_by(
                    user_id=self.user_id, **where).first()

            match method, *path:
                case "POST", "budgets":
                    row = find(db.Budget, **{
                        name: body.get(name) or ""
                        for name in ("year", "month", "category", "subcategory")})
                    return (budget_revision(row.id, row.budgeted_eur) if row
                            else NEW_BUDGET)
                case "POST", "budgets", "overall":
                    return overall_budget_revision(
                        db.get_settings(self.user_id)["monthly_budget"])
                case "DELETE", "budgets", budget_id:
                    row = find(db.Budget, id=budget_id)
                    return (budget_revision(row.id, row.budgeted_eur) if row
                            else "gone")
                case "POST", "savings", "goals", ("rename" | "archive"):
                    return goal_revision(_live_rows(
                        session, self.user_id,
                        body.get("old_name") or body.get("goal_name")))
                case "POST", "savings", "rows", _, "restore":
                    row = find(db.Savings, id=row_id)
                case ("POST", "savings", "terms", _,
                      ("settle" | "archive" | "restore")):
                    row = find(db.SavingsAccount, id=row_id)
                case _:
                    return None
            return row_revision(row) if row else "gone"


def code(response):
    return response.status_code, response.json()["error"]["code"]


@contextmanager
def signed_in(username="desktop_account"):
    db.init_db()
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("test1234"), username)
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as client:
        client.headers["Origin"] = "http://testserver"
        client.post(f"{API}/session/exchange", json={"secret": "s"})
        login = client.post(f"{API}/session/login",
                            json={"username": username, "password": "test1234"})
        assert login.status_code == 200, login.text
        yield Desktop(client, user_id, login.json()["csrf_token"])
    db.delete_user_account(user_id)
