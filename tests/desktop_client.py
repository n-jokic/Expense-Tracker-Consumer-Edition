"""The signed-in desktop client behind the ``desktop`` fixture (conftest.py)."""

from contextlib import contextmanager
from datetime import date

from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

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
