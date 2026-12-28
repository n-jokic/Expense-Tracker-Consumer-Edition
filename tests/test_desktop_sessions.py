"""Loopback desktop session and CSRF contract tests."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore
from server.desktop import dependencies as desktop_dependencies

desktop_module = import_module("server.desktop.app")


@contextmanager
def _fake_session():
    class Query:
        def filter(self, *_args): return self
        def first(self):
            return SimpleNamespace(id=7, username="a", email="a@example.test",
                                   display_name="A", household_id=None,
                                   onboarding_complete=True)
    class Session:
        def query(self, *_args): return Query()
    yield Session()


def test_startup_secret_exchanges_once_and_login_sets_strict_cookie(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr(desktop_module, "get_household_by_member", lambda _uid: None)
    monkeypatch.setattr(desktop_module, "get_session", _fake_session)
    monkeypatch.setattr("auth.login_user", lambda username, password: (
        True, {"id": 7, "username": username, "email": "a@example.test",
               "display_name": "A", "household_id": None}, "Welcome"))
    with TestClient(app) as client:
        response = client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        assert response.status_code == 200 and response.json() == {"ready": True}
        bootstrap = client.cookies.get("expense_tracker_bootstrap")
        login = client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"}, headers={"Origin": "http://testserver"})
        assert login.status_code == 200
        assert login.json()["csrf_token"]
        cookie = login.cookies.get("expense_tracker_session")
        assert cookie
        session = client.get("/api/web/v1/session").json()
        assert session["authenticated"] is True
        assert session["csrf_token"] == login.json()["csrf_token"]
        assert client.cookies.get("expense_tracker_bootstrap") not in (None, bootstrap)
        client.cookies.clear()
        client.cookies.set("expense_tracker_bootstrap", bootstrap)
        assert client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"}, headers={"Origin": "http://testserver"}).status_code == 401


def test_a_page_can_sign_in_at_any_time_after_the_start(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("server.desktop.sessions.time.monotonic", lambda: clock[0])
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr(desktop_module, "get_household_by_member", lambda _uid: None)
    monkeypatch.setattr(desktop_module, "get_session", _fake_session)
    monkeypatch.setattr("auth.login_user", lambda *_args: (
        True, {"id": 7, "username": "a", "email": "a@example.test",
               "display_name": "A", "household_id": None}, "Welcome"))

    def sign_in(client):
        return client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"},
                           headers={"Origin": "http://testserver"}).status_code

    with TestClient(app) as client:
        started = client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        # The browser must not drop the cookie either.
        assert "max-age" not in started.headers["set-cookie"].lower()
        clock[0] += 24 * 60 * 60
        assert sign_in(client) == 200
        # The session ends by its time limit, without a sign-out.
        clock[0] += store.session_ttl_seconds + 1
        assert client.get("/api/web/v1/me").status_code == 401
        assert sign_in(client) == 200
        store.revoke_user(7)
        assert client.get("/api/web/v1/me").status_code == 401
        assert sign_in(client) == 200
    with TestClient(app) as stranger:
        assert sign_in(stranger) == 401


def test_logout_requires_csrf(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr(desktop_module, "get_household_by_member", lambda _uid: None)
    monkeypatch.setattr(desktop_module, "get_session", _fake_session)
    monkeypatch.setattr("auth.login_user", lambda *_args: (
        True, {"id": 7, "username": "a", "email": "a@example.test",
               "display_name": "A", "household_id": None}, "Welcome"))
    with TestClient(app) as client:
        client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        login = client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"}, headers={"Origin": "http://testserver"})
        assert client.delete("/api/web/v1/session").status_code == 403
        assert client.delete("/api/web/v1/session",
                             headers={"X-CSRF-Token": client.get("/api/web/v1/session").json()["csrf_token"]}).json() == {"authenticated": False}


def test_session_does_not_expose_csrf_without_cookie_authentication(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    with TestClient(app) as client:
        assert client.get("/api/web/v1/session").json() == {
            "authenticated": False, "user": None, "csrf_token": None,
            "setup_complete": None, "registration_enabled": True,
        }


def test_bearer_mutations_are_allowed_without_cookie_but_cookie_mix_is_rejected(monkeypatch):
    monkeypatch.setattr(desktop_dependencies, "device_by_token", lambda token: {"user_id": 7})
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    with TestClient(app) as client:
        assert client.delete("/api/web/v1/session", headers={"Authorization": "Bearer token"}).json() == {"authenticated": False}
        client.cookies.set("expense_tracker_session", "desktop-session")
        response = client.delete("/api/web/v1/session", headers={"Authorization": "Bearer token"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "SESSION_REQUIRED"


def test_invalid_bearer_does_not_fall_back_to_cookie(monkeypatch):
    monkeypatch.setattr(desktop_dependencies, "device_by_token", lambda token: None)
    store = DesktopSessionStore("startup-secret")
    token, _csrf = store.issue(7)
    app = create_app(session_store=store)
    with TestClient(app) as client:
        client.cookies.set("expense_tracker_session", token)
        response = client.get("/api/web/v1/session", headers={"Authorization": "Bearer invalid"})
        assert response.status_code == 200
        assert response.json() == {
            "authenticated": False, "user": None, "csrf_token": None,
            "setup_complete": None, "registration_enabled": True}


def test_invalid_login_does_not_consume_bootstrap(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr(desktop_module, "get_household_by_member", lambda _uid: None)
    monkeypatch.setattr(desktop_module, "get_session", _fake_session)
    monkeypatch.setattr("auth.login_user", lambda username, password: (
        password == "correct", {"id": 7, "username": username, "email": "a@example.test",
                                  "display_name": "A", "household_id": None}, "Welcome"))
    with TestClient(app) as client:
        client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        headers = {"Origin": "http://testserver"}
        assert client.post("/api/web/v1/session/login", json={"username": "a", "password": "wrong"}, headers=headers).status_code == 401
        assert client.post("/api/web/v1/session/login", json={"username": "a", "password": "correct"}, headers=headers).status_code == 200


def test_concurrent_valid_logins_consume_bootstrap_once(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr(desktop_module, "get_household_by_member", lambda _uid: None)
    monkeypatch.setattr(desktop_module, "get_session", _fake_session)
    ready = __import__("threading").Barrier(2)

    def login_user(*_args):
        ready.wait()
        return True, {"id": 7, "username": "a", "email": "a@example.test",
                      "display_name": "A", "household_id": None}, "Welcome"

    monkeypatch.setattr("auth.login_user", login_user)
    with TestClient(app) as setup_client:
        setup_client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        bootstrap = setup_client.cookies.get("expense_tracker_bootstrap")

    def login():
        with TestClient(app) as client:
            client.cookies.set("expense_tracker_bootstrap", bootstrap)
            return client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"},
                               headers={"Origin": "http://testserver"}).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(lambda _index: login(), range(2)))
    assert sorted(statuses) == [200, 401]


def test_login_requires_same_origin(monkeypatch):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr("auth.login_user", lambda *_args: (True, {"id": 7}, "Welcome"))
    with TestClient(app) as client:
        client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        response = client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"},
                               headers={"Origin": "http://evil.test"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ORIGIN_INVALID"


@pytest.mark.parametrize("origin", [None, "null"])
def test_login_rejects_missing_or_null_origin(monkeypatch, origin):
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    monkeypatch.setattr("auth.login_user", lambda *_args: (True, {"id": 7}, "Welcome"))
    with TestClient(app) as client:
        client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"})
        headers = {} if origin is None else {"Origin": origin}
        response = client.post("/api/web/v1/session/login", json={"username": "a", "password": "x"}, headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ORIGIN_INVALID"


def test_health_is_unauthenticated_nonsecret_and_independent_of_the_startup_secret():
    """N2: readiness polls /health without any auth or secret material, and the
    health answer never depends on (or leaks) the startup secret."""
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    with TestClient(app) as client:
        ok = client.get("/health")
        assert ok.status_code == 200
        assert ok.json() == {"status": "ok"}
        assert "startup-secret" not in ok.text
        assert all("startup-secret" not in str(value) for value in ok.headers.values())

        # Readiness must stay accurate regardless of auth state: garbage auth
        # material and unknown cookies must not flip /health to 401/403/500.
        assert client.get("/health", headers={"Authorization": "Bearer garbage"}).status_code == 200
        client.cookies.set("expense_tracker_session", "stale-session")
        assert client.get("/health", headers={"X-Startup-Secret": "startup-secret"}).status_code == 200
        assert client.get("/health").json() == {"status": "ok"}
        client.cookies.clear()

        # A failed exchange (wrong secret) must not change the health answer.
        rejected = client.post("/api/web/v1/session/exchange", json={"secret": "wrong"})
        assert rejected.status_code == 401
        assert client.get("/health").json() == {"status": "ok"}


def test_startup_secret_exchange_is_repeatable_and_bootstrap_token_is_single_use():
    """N2 pin of the actual secret lifecycle: the startup secret is a launcher-
    capability, NOT burned by exchange -- readiness polling never consumes it and
    a WebView page reload may exchange again, each time minting an independent
    bootstrap token. The single-use boundary is the bootstrap token, which is
    consumed exactly once at login (pinned here and by
    test_concurrent_valid_logins_consume_bootstrap_once)."""
    store = DesktopSessionStore("startup-secret")
    app = create_app(session_store=store)
    with TestClient(app) as client:
        assert client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"}).status_code == 200
        assert client.post("/api/web/v1/session/exchange", json={"secret": "startup-secret"}).status_code == 200

    first = store.exchange("startup-secret")
    second = store.exchange("startup-secret")
    assert first is not None and second is not None and first != second

    # The bootstrap token is single-use: consumed once, rejected afterwards,
    # while the other token stays independently valid.
    assert store.consume_bootstrap_after_auth(first) is True
    assert store.consume_bootstrap_after_auth(first) is False
    assert store.consume_bootstrap_after_auth(second) is True
    assert store.exchange("startup-secret") is not None
