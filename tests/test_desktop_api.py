"""Contract tests for the first desktop FastAPI slice."""

from contextlib import contextmanager
import json
from types import SimpleNamespace
import uuid

from fastapi.testclient import TestClient
from fastapi.exceptions import RequestValidationError
from importlib import import_module

from auth import hash_password
from db import create_user, delete_user_account, init_db

desktop_app = import_module("server.desktop.app")
desktop_dependencies = import_module("server.desktop.dependencies")
from server.desktop.app import app
from server.desktop.dependencies import get_current_user
from server.desktop.sessions import DesktopSessionStore


def _authorized() -> dict[str, object]:
    return {
        "id": 7, "user_id": 7, "username": "luna", "email": "luna@example.test",
        "display_name": "Luna", "household_id": None,
    }


@contextmanager
def _session_for_user(user: dict[str, object]):
    class Query:
        def filter(self, *_args):
            return self

        def first(self):
            return SimpleNamespace(**user)

    class Session:
        def query(self, *_args):
            return Query()

    yield Session()


def _web_session_client(tmp_path):
    """Real-app session bootstrap mirroring tests/test_desktop_dashboard_api.py:
    startup secret -> exchange -> login, returning (client, csrf_token)."""
    client, csrf_token, _user_id = _web_session_user(tmp_path)
    return client, csrf_token


def _web_session_user(tmp_path):
    """_web_session_client that also returns the logged-in user id (for
    post-test cleanup of household state)."""
    init_db()
    username = f"desktop_api_{uuid.uuid4().hex[:10]}"
    user_id = create_user(username, f"{username}@example.test",
                          hash_password("password123"), "Desktop API User")
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    client = TestClient(desktop_app.create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], int(user_id)


def test_unauthenticated_session_and_protected_routes_have_stable_errors() -> None:
    with TestClient(app) as client:
        assert client.get("/api/web/v1/session").json() == {
            "authenticated": False, "user": None, "csrf_token": None,
            "setup_complete": None, "registration_enabled": True}
        response = client.get("/api/web/v1/me")
        assert response.status_code == 401
        assert response.json() == {"error": {"code": "UNAUTHENTICATED", "message": "Authentication required", "details": None}}


def test_health_has_stable_payload() -> None:
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}


def test_invalid_bearer_token_has_exact_error_envelope(monkeypatch) -> None:
    monkeypatch.setattr(desktop_dependencies, "device_by_token", lambda token: None)
    with TestClient(app) as client:
        response = client.get("/api/web/v1/me", headers={"Authorization": "Bearer invalid"})
        assert response.status_code == 401
        assert response.json() == {"error": {"code": "UNAUTHENTICATED", "message": "Authentication required", "details": None}}


def test_bearer_device_id_is_not_treated_as_user_id(monkeypatch) -> None:
    monkeypatch.setattr(desktop_dependencies, "device_by_token", lambda token: {
        "id": 99, "user_id": 7, "name": "Desktop", "last_sync_at": None,
    })
    monkeypatch.setattr(desktop_app, "get_session", lambda: _session_for_user({
        "id": 7, "username": "luna", "email": "luna@example.test", "display_name": "Luna", "household_id": None,
    }))
    monkeypatch.setattr(desktop_app, "get_household_by_member", lambda uid: None)
    with TestClient(app) as client:
        response = client.get("/api/web/v1/me", headers={"Authorization": "Bearer device-token"})
    assert response.status_code == 200
    assert response.json()["id"] == 7
    assert "device_id" not in response.json()


def test_validation_error_details_are_json_safe() -> None:
    response = desktop_app._validation_error(None, RequestValidationError([{
        "type": "value_error", "loc": ("body", "token"), "msg": "invalid value",
        "input": "secret-token", "ctx": {"error": ValueError("secret-token")},
    }]))
    body = json.loads(response.body)
    assert response.status_code == 422
    assert body == {"error": {"code": "VALIDATION_ERROR", "message": "Request validation failed", "details": [{
        "loc": ["body", "token"], "type": "value_error", "msg": "invalid value",
    }]}}


def test_malformed_and_conflicting_principals_are_structured_errors():
    for principal, code, message in (
        ({"user_id": "7"}, "INVALID_PRINCIPAL", "Authentication principal is invalid"),
        ({"id": 7, "user_id": 8}, "CONFLICTING_PRINCIPAL_IDS", "Authentication principal IDs conflict"),
        ({"user": {"id": 7, "user_id": 8}}, "CONFLICTING_PRINCIPAL_IDS", "Authentication principal IDs conflict"),
        ({"id": 7, "user": {"id": 8}}, "CONFLICTING_PRINCIPAL_IDS", "Authentication principal IDs conflict"),
        ({"user_id": 7, "user": {"user_id": 8}}, "CONFLICTING_PRINCIPAL_IDS", "Authentication principal IDs conflict"),
    ):
        app.dependency_overrides[get_current_user] = lambda principal=principal: principal
        try:
            with TestClient(app) as client:
                response = client.get("/api/web/v1/bootstrap")
                assert response.status_code == 422
                assert response.json() == {"error": {"code": code, "message": message, "details": None}}
        finally:
            app.dependency_overrides.clear()


def test_unknown_route_and_wrong_method_use_exact_error_envelope() -> None:
    with TestClient(app) as client:
        not_found = client.get("/api/web/v1/missing")
        assert not_found.status_code == 404
        assert not_found.json() == {
            "error": {"code": "ROUTE_NOT_FOUND", "message": "Route not found", "details": None}
        }

        wrong_method = client.post("/health")
        assert wrong_method.status_code == 405
        assert wrong_method.json() == {
            "error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed", "details": None}
        }

        assert client.post("/api/web/v1/me").json() == {
            "error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed", "details": None}
        }
        assert client.post("/api/web/v1").json() == {
            "error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed", "details": None}
        }


def test_api_prefix_and_head_paths_do_not_fall_back_to_spa() -> None:
    with TestClient(app) as client:
        response = client.get("/api/web/v1")
        assert response.status_code == 404
        assert response.json() == {
            "error": {"code": "ROUTE_NOT_FOUND", "message": "Route not found", "details": None}
        }
        assert client.head("/api/web/v1/missing").status_code == 404


def test_health_head_is_reserved_for_structured_method_error() -> None:
    with TestClient(app) as client:
        response = client.head("/health")
        assert response.status_code == 405
        assert response.headers["content-type"] == "application/json"


def test_user_id_only_principal_uses_safe_defaults(monkeypatch) -> None:
    monkeypatch.setattr(desktop_app, "get_session", lambda: _session_for_user({
        "id": 7, "username": "luna", "email": "luna@example.test", "display_name": "Luna", "household_id": None,
    }))
    monkeypatch.setattr(desktop_app, "get_household_by_member", lambda uid: None)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": 7}
    try:
        with TestClient(app) as client:
            response = client.get("/api/web/v1/me")
            assert response.status_code == 200
            assert response.json() == {
                "id": 7, "username": "luna", "email": "luna@example.test", "display_name": "Luna", "household_id": None,
                "household": None,
            }
    finally:
        app.dependency_overrides.clear()


def test_malformed_principal_fields_are_structured_errors() -> None:
    for field, value in (
        ("username", 7), ("email", 7), ("display_name", 7),
        ("household_id", "3"), ("id", "7"), ("id", None),
    ):
        principal = {"user_id": 7, field: value}
        app.dependency_overrides[get_current_user] = lambda principal=principal: principal
        try:
            with TestClient(app) as client:
                response = client.get("/api/web/v1/bootstrap")
                assert response.status_code == 422
                assert response.json() == {
                    "error": {"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid", "details": None}
                }
        finally:
            app.dependency_overrides.clear()


def test_authorized_session_and_bootstrap_use_injected_auth(monkeypatch) -> None:
    monkeypatch.setattr(desktop_app, "get_settings", lambda uid: {
        "default_currency": "EUR", "monthly_budget": 1000.0, "fun_money": 50.0,
        "fun_categories": ["Dining Out"], "travel_budget": 0.0,
        "travel_categories": ["Travel"], "salary_day": 1,
        "bill_reminder_days": 2, "agent_confirm_threshold_eur": 500.0,
        "currency_rates": None, "exchange_rate": 117.0,
    })
    monkeypatch.setattr(desktop_app, "effective_taxonomy", lambda uid: (["Groceries"], {"Groceries": ["Groceries"]}))
    monkeypatch.setattr(desktop_app, "get_data_revision", lambda uid: 3)
    monkeypatch.setattr(desktop_app, "_setup_complete", lambda uid: True)
    monkeypatch.setattr(desktop_app, "get_household_by_member", lambda uid: None)
    app.dependency_overrides[get_current_user] = _authorized
    try:
        with TestClient(app) as client:
            session = client.get("/api/web/v1/session")
            assert session.status_code == 200
            assert session.json()["user"]["username"] == "luna"
            assert client.get("/api/web/v1/me").status_code == 200
            response = client.get("/api/web/v1/bootstrap")
            assert response.status_code == 200
            body = response.json()
            assert body["user_id"] == 7
            assert body["revision"] == 3
            assert body["taxonomy"] == {"categories": ["Groceries"], "subcategories": {"Groceries": ["Groceries"]}}
            assert body["settings"]["monthly_budget"] == 1000.0
            assert "currency_rates" not in body["settings"]
    finally:
        app.dependency_overrides.clear()


def test_household_members_are_allowlisted(monkeypatch) -> None:
    monkeypatch.setattr(desktop_app, "get_household_by_member", lambda uid: {"id": 3, "name": "Home", "invite_code": "SECRET"})
    monkeypatch.setattr(desktop_app, "get_household_members", lambda household_id: [
        {"id": 7, "display_name": "Luna", "password_hash": "SECRET", "invite_code": "SECRET"},
    ])
    app.dependency_overrides[get_current_user] = _authorized
    try:
        with TestClient(app) as client:
            body = client.get("/api/web/v1/me").json()
            assert body["household"] == {"id": 3, "name": "Home", "members": [{"id": 7, "display_name": "Luna"}]}
    finally:
        app.dependency_overrides.clear()


def test_openapi_contains_only_the_desktop_slice() -> None:
    spec = app.openapi()
    paths = spec["paths"]
    assert set(paths) == {
        "/api/web/v1/session", "/api/web/v1/session/exchange",
        "/api/web/v1/session/login", "/api/web/v1/session/register",
        "/api/web/v1/setup/preferences", "/api/web/v1/setup/opening",
        "/api/web/v1/setup/opening/preview", "/api/web/v1/me",
        "/api/web/v1/bootstrap", "/api/web/v1/dashboard-catalog",
                "/api/web/v1/dashboards", "/api/web/v1/dashboards/{dashboard_id}", "/health",
                "/api/web/v1/dashboards/{dashboard_id}/data", "/api/web/v1/panel-previews",
                "/api/web/v1/dashboard-drafts",
                "/api/web/v1/home/overview", "/api/web/v1/home/household",
                "/api/web/v1/home/presets", "/api/web/v1/home/presets/{preset_id}/log",
                "/api/web/v1/home/panels", "/api/web/v1/home/panels/{panel_id}",
                "/api/web/v1/home/panels/{panel_id}/move",
                "/api/web/v1/home", "/api/web/v1/home/charts", "/api/web/v1/activity/expenses",
                "/api/web/v1/activity/expenses/{expense_id}", "/api/web/v1/activity/undo",
                "/api/web/v1/activity/expenses/{expense_id}/restore",
                "/api/web/v1/activity/expenses/trash", "/api/web/v1/activity/history",
                "/api/web/v1/activity/email/parse", "/api/web/v1/activity/email/fetch",
                "/api/web/v1/activity/email/seen",
                "/api/web/v1/activity/import/parse", "/api/web/v1/activity/import/apply",
                "/api/web/v1/activity/categorization/suggest",
                "/api/web/v1/activity/receipts/analyze", "/api/web/v1/activity/receipts/items",
                "/api/web/v1/travel", "/api/web/v1/travel/trips",
                "/api/web/v1/travel/trips/{trip_id}/update",
                "/api/web/v1/travel/trips/{trip_id}/delete",
                "/api/web/v1/travel/trips/{trip_id}/weather",
                "/api/web/v1/travel/overview", "/api/web/v1/travel/settings",
                "/api/web/v1/travel/places",
                "/api/web/v1/plan", "/api/web/v1/insights",
                "/api/web/v1/insights/cycle", "/api/web/v1/insights/overview",
                "/api/web/v1/insights/summary",
                "/api/web/v1/wealth", "/api/web/v1/household", "/api/web/v1/audit-log",
                "/api/web/v1/rewards", "/api/web/v1/rewards/check",
                "/api/web/v1/rewards/fun-money", "/api/web/v1/rewards/milestones",
                "/api/web/v1/rewards/milestones/{milestone_id}",
                "/api/web/v1/portfolio", "/api/web/v1/portfolio/buys",
                "/api/web/v1/portfolio/holdings/{holding_id}/sell",
                "/api/web/v1/portfolio/holdings/{holding_id}",
                "/api/web/v1/portfolio/prices/refresh",
                "/api/web/v1/portfolio/import/preview",
                "/api/web/v1/portfolio/import",
                "/api/web/v1/settings", "/api/web/v1/settings/rates/refresh",
                "/api/web/v1/settings/ai", "/api/web/v1/settings/ai/test-summary",
                "/api/web/v1/household/join", "/api/web/v1/household/leave",
                "/api/web/v1/household/members/{member_id}/kick",
                "/api/web/v1/household/share-prefs",
                "/api/web/v1/household/invite/regenerate",
                "/api/web/v1/plan/budgets", "/api/web/v1/plan/budgets/overall",
                "/api/web/v1/plan/budgets/suggestions",
                "/api/web/v1/plan/budgets/{budget_id}",
                "/api/web/v1/plan/savings/goals",
                "/api/web/v1/plan/savings/goals/rename",
                "/api/web/v1/plan/savings/goals/archive",
                "/api/web/v1/plan/savings/deposit",
                "/api/web/v1/plan/savings/withdraw",
                "/api/web/v1/plan/savings/entries",
                "/api/web/v1/plan/savings/entries/{entry_id}",
                "/api/web/v1/plan/savings/terms/{account_id}",
                "/api/web/v1/plan/savings/rows/{savings_id}/restore",
                "/api/web/v1/plan/savings/terms",
                "/api/web/v1/plan/savings/terms/{account_id}/settle",
                "/api/web/v1/plan/savings/terms/{account_id}/archive",
                "/api/web/v1/plan/savings/terms/{account_id}/restore",
                "/api/web/v1/plan/savings/interest/post",
                "/api/web/v1/plan/recurring", "/api/web/v1/plan/recurring/reorder",
                "/api/web/v1/plan/recurring/{template_id}",
                "/api/web/v1/plan/recurring/{template_id}/log",
                "/api/web/v1/plan/loans", "/api/web/v1/plan/loans/{loan_id}",
                "/api/web/v1/plan/loans/{loan_id}/payments",
                "/api/web/v1/plan/loans/{loan_id}/early-repayment",
                "/api/web/v1/plan/loans/{loan_id}/archive",
                "/api/web/v1/plan/loans/{loan_id}/reopen",
                "/api/web/v1/plan/purchases", "/api/web/v1/plan/purchases/reorder",
                "/api/web/v1/plan/purchases/{purchase_id}",
                "/api/web/v1/plan/purchases/{purchase_id}/buy",
                "/api/web/v1/plan/purchases/{purchase_id}/refund",
                "/api/web/v1/ml/models",
                "/api/web/v1/ml/models/{model_id}/activate",
                "/api/web/v1/ml/models/{model_id}/deactivate",
                "/api/web/v1/ml/models/{model_id}/discard",
                "/api/web/v1/ask", "/api/web/v1/ask/apply",
                "/api/web/v1/account/password", "/api/web/v1/account/delete",
                "/api/web/v1/data", "/api/web/v1/data/export.zip",
                "/api/web/v1/data/exports/{name}", "/api/web/v1/data/backup",
                "/api/web/v1/data/github", "/api/web/v1/data/github/run",
                "/api/web/v1/data/inbox",
                "/api/web/v1/data/email", "/api/web/v1/data/email/test",
                "/api/web/v1/sync", "/api/web/v1/sync/pairing-codes",
                "/api/web/v1/sync/devices/{device_id}/revoke",
                "/api/web/v1/sync/conflicts/{conflict_id}/resolve",
                "/api/web/v1/settings/categories", "/api/web/v1/settings/categories/edit",
                "/api/web/v1/settings/categories/reorder", "/api/web/v1/settings/categories/delete",
                "/api/web/v1/income", "/api/web/v1/income/setup",
                "/api/web/v1/income/entries",
                "/api/web/v1/income/entries/{income_id}",
                "/api/web/v1/income/entries/{income_id}/restore",
                "/api/web/v1/income/salary", "/api/web/v1/income/raises",
                "/api/web/v1/income/cards", "/api/web/v1/income/cards/{card_id}",
                "/api/web/v1/income/allocation",
        }
    for path, operation in ((path, operation) for path, item in paths.items() for operation in item.values() if isinstance(operation, dict)):
        if path.startswith("/api/web/v1/dashboard"):
            continue
        if "responses" not in operation:
            continue
        assert all(status in operation["responses"] for status in ("401", "404", "405", "422", "500"))
        assert operation["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith("ErrorResponse")
        for status in ("401", "404", "405", "500"):
            assert operation["responses"][status]["content"]["application/json"]["schema"]["$ref"].endswith("ErrorResponse")


_UNAUTHENTICATED = {"error": {"code": "UNAUTHENTICATED", "message": "Authentication required", "details": None}}
_CSRF_INVALID = {"error": {"code": "CSRF_INVALID", "message": "CSRF token is missing or invalid", "details": None}}
_IMPORT_RECEIPT_POST_PATHS = (
    "/api/web/v1/activity/import/parse",
    "/api/web/v1/activity/import/apply",
    "/api/web/v1/activity/receipts/analyze",
    "/api/web/v1/activity/receipts/items",
)
_PLAN_BUDGET_POST_PATHS = (
    "/api/web/v1/plan/budgets",
    "/api/web/v1/plan/budgets/overall",
)
_PLAN_SAVINGS_POST_PATHS = (
    "/api/web/v1/plan/savings/goals",
    "/api/web/v1/plan/savings/goals/rename",
    "/api/web/v1/plan/savings/goals/archive",
    "/api/web/v1/plan/savings/deposit",
    "/api/web/v1/plan/savings/withdraw",
    "/api/web/v1/plan/savings/rows/00000000-0000-0000-0000-000000000001/restore",
    "/api/web/v1/plan/savings/terms",
    "/api/web/v1/plan/savings/terms/00000000-0000-0000-0000-000000000002/settle",
    "/api/web/v1/plan/savings/terms/00000000-0000-0000-0000-000000000003/archive",
    "/api/web/v1/plan/savings/terms/00000000-0000-0000-0000-000000000004/restore",
    "/api/web/v1/plan/savings/interest/post",
)


def test_activity_categorization_suggest_requires_authentication() -> None:
    with TestClient(app) as client:
        response = client.get("/api/web/v1/activity/categorization/suggest",
                              params={"description": "groceries"})
        assert response.status_code == 401
        assert response.json() == _UNAUTHENTICATED


def test_home_charts_requires_authentication() -> None:
    with TestClient(app) as client:
        response = client.get("/api/web/v1/home/charts", params={"period": "current"})
        assert response.status_code == 401
        assert response.json() == _UNAUTHENTICATED


def test_audit_log_requires_authentication() -> None:
    with TestClient(app) as client:
        response = client.get("/api/web/v1/audit-log")
        assert response.status_code == 401
        assert response.json() == _UNAUTHENTICATED


def test_activity_import_and_receipt_posts_require_authentication() -> None:
    with TestClient(app) as client:
        for path in _IMPORT_RECEIPT_POST_PATHS:
            response = client.post(path)
            assert response.status_code == 401, path
            assert response.json() == _UNAUTHENTICATED


def test_activity_import_and_receipt_posts_require_csrf(tmp_path) -> None:
    client, csrf_token = _web_session_client(tmp_path)
    try:
        for path in _IMPORT_RECEIPT_POST_PATHS:
            response = client.post(path)
            assert response.status_code == 403, path
            assert response.json() == _CSRF_INVALID
        authorized = client.post("/api/web/v1/activity/import/apply",
                                 headers={"X-CSRF-Token": csrf_token})
        assert authorized.status_code != 403
    finally:
        client.close()


def test_plan_budget_routes_require_authentication() -> None:
    with TestClient(app) as client:
        unauth_get = client.get("/api/web/v1/plan/budgets",
                                params={"year": 2026, "month": 8})
        assert unauth_get.status_code == 401
        assert unauth_get.json() == _UNAUTHENTICATED
        for path in _PLAN_BUDGET_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 401, path
            assert response.json() == _UNAUTHENTICATED
        unauth_delete = client.delete("/api/web/v1/plan/budgets/1")
        assert unauth_delete.status_code == 401
        assert unauth_delete.json() == _UNAUTHENTICATED


def test_plan_budget_mutations_require_csrf(tmp_path) -> None:
    client, csrf_token = _web_session_client(tmp_path)
    try:
        get_response = client.get("/api/web/v1/plan/budgets")
        assert get_response.status_code == 200
        for path in _PLAN_BUDGET_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 403, path
            assert response.json() == _CSRF_INVALID
        delete_response = client.delete("/api/web/v1/plan/budgets/1")
        assert delete_response.status_code == 403
        assert delete_response.json() == _CSRF_INVALID

        headers = {"X-CSRF-Token": csrf_token}
        upsert = client.post("/api/web/v1/plan/budgets", headers=headers,
                             json={"year": 2026, "month": 8,
                                   "category": "Groceries",
                                   "subcategory": "", "amount": 250.0})
        assert upsert.status_code == 200, upsert.json()
        assert upsert.json()["message"] == "Budget saved."
        budget_id = upsert.json()["affected_ids"][0]
        overall = client.post("/api/web/v1/plan/budgets/overall",
                              headers=headers, json={"amount": 1500.0})
        assert overall.status_code == 200
        assert overall.json()["message"] == "Overall monthly budget saved."
        deleted = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                                headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["message"] == "Budget deleted."
        gone = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                             headers=headers)
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "BUDGET_NOT_FOUND"
    finally:
        client.close()


def test_plan_savings_routes_require_authentication() -> None:
    with TestClient(app) as client:
        for path in ("/api/web/v1/plan/savings/goals",
                     "/api/web/v1/plan/savings/terms"):
            unauth_get = client.get(path)
            assert unauth_get.status_code == 401, path
            assert unauth_get.json() == _UNAUTHENTICATED
        for path in _PLAN_SAVINGS_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 401, path
            assert response.json() == _UNAUTHENTICATED


def test_plan_savings_mutations_require_csrf(tmp_path) -> None:
    client, csrf_token = _web_session_client(tmp_path)
    try:
        for path in ("/api/web/v1/plan/savings/goals",
                     "/api/web/v1/plan/savings/terms"):
            get_response = client.get(path)
            assert get_response.status_code == 200   # read control: auth passed
        for path in _PLAN_SAVINGS_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 403, path
            assert response.json() == _CSRF_INVALID

        # Positive control: with the CSRF token the request reaches the
        # service — a deposit from an empty pool is rejected by the FIN-04
        # guard (422 INSUFFICIENT_FUNDS), never by auth or CSRF.
        headers = {"X-CSRF-Token": csrf_token}
        positive = client.post("/api/web/v1/plan/savings/deposit",
                               headers=headers,
                               json={"goal_name": "NoPool", "amount": 10.0})
        assert positive.status_code == 422
        assert positive.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
        # 5E-1 positive control: the interest posting reaches the service
        # and reports the nothing-due no-op (changed=false).
        interest = client.post("/api/web/v1/plan/savings/interest/post",
                               headers=headers, json={})
        assert interest.status_code == 200, interest.json()
        assert interest.json()["message"] == "No interest due."
        assert interest.json()["changed"] is False
    finally:
        client.close()


_HOUSEHOLD_POST_PATHS = (
    "/api/web/v1/household",
    "/api/web/v1/household/join",
    "/api/web/v1/household/leave",
    "/api/web/v1/household/members/7/kick",
    "/api/web/v1/household/share-prefs",
    "/api/web/v1/household/invite/regenerate",
)


def test_household_routes_require_authentication() -> None:
    with TestClient(app) as client:
        unauth_get = client.get("/api/web/v1/household")
        assert unauth_get.status_code == 401
        assert unauth_get.json() == _UNAUTHENTICATED
        for path in _HOUSEHOLD_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 401, path
            assert response.json() == _UNAUTHENTICATED


def test_household_wrong_method_uses_exact_error_envelope() -> None:
    with TestClient(app) as client:
        response = client.delete("/api/web/v1/household")
        assert response.status_code == 405
        assert response.json() == {
            "error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed", "details": None}
        }


def test_household_mutations_require_csrf(tmp_path) -> None:
    client, csrf_token, user_id = _web_session_user(tmp_path)
    try:
        get_response = client.get("/api/web/v1/household")
        assert get_response.status_code == 200   # read control: auth passed
        for path in _HOUSEHOLD_POST_PATHS:
            response = client.post(path, json={})
            assert response.status_code == 403, path
            assert response.json() == _CSRF_INVALID

        # Positive control: with the CSRF token the request reaches the
        # household service and creates the household (never a 401/403).
        headers = {"X-CSRF-Token": csrf_token}
        created = client.post("/api/web/v1/household", headers=headers,
                              json={"name": "Csrf House"})
        assert created.status_code == 200, created.json()
        assert created.json()["message"] == "Household created!"
        assert created.json()["changed"] is True
        assert created.json()["invite_code"]
    finally:
        client.close()
        from db import leave_household
        leave_household(user_id)
        delete_user_account(user_id)


def test_household_join_validation_uses_project_envelope(tmp_path) -> None:
    client, csrf_token = _web_session_client(tmp_path)
    try:
        response = client.post("/api/web/v1/household/join",
                               headers={"X-CSRF-Token": csrf_token}, json={})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        client.close()
