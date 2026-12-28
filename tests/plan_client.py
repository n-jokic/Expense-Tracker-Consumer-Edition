"""Signed-in desktop client for the Plan action tests (NJO-13)."""

from contextlib import contextmanager

from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore


def new_user(username: str) -> int:
    db.init_db()
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


class PlanClient:
    """The signed-in desktop client of one user."""

    def __init__(self, client: TestClient, url: str, user_id: int, csrf: str):
        self.client, self.url = client, url
        self.user_id, self.csrf = user_id, csrf

    def send(self, method, path, body=None, *, rev=None, key=None):
        headers = {"X-CSRF-Token": self.csrf}
        if rev is not None:
            headers["If-Match"] = rev
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.request(method, self.url + path, json=body,
                                   headers=headers)

    def items(self):
        return self.client.get(self.url).json()["items"]


@contextmanager
def signed_in(username: str, url: str, client_type=PlanClient):
    user_id = new_user(username)
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as client:
        client.headers["Origin"] = "http://testserver"
        client.post("/api/web/v1/session/exchange", json={"secret": "s"})
        login = client.post("/api/web/v1/session/login",
                            json={"username": username, "password": "test1234"})
        assert login.status_code == 200, login.text
        yield client_type(client, url, user_id, login.json()["csrf_token"])
    db.delete_user_account(user_id)


def code(response):
    return response.status_code, response.json()["error"]["code"]
