"""Dashboard draft proposals — Wave-6 characterization regeneration.

The original tests/test_desktop_dashboard_drafts.py was destroyed in the
2026-09-07 incident and was never recoverable. This file re-pins the EXISTING
draft surface (server/desktop/dashboard_drafts.py) as it behaves TODAY; every
expectation was derived from live probes of the real desktop app. No
production code was touched.

Surface truth (and a deliberate scope note): POST /api/web/v1/dashboard-drafts
is a STATELESS draft generator. There is no draft persistence — no create/
list/promote/apply/delete lifecycle, no per-user draft storage, no limits
table. The endpoint deterministically converts an instruction (+ optional
current definition) into either a READY validated definition or a
NEEDS_CLARIFICATION question, and any persistence is the CLIENT applying the
draft through POST /dashboards. These tests pin exactly that behavior:

* READY path: any instruction containing spend/expense/budget (case-folded)
  appends a deterministic "Spending by month" Line/CURRENCY panel over the
  canonical EXPENSES/expense.total-by-month query; the response body shape,
  explanation, warning and diff payload are pinned byte-exactly (modulo the
  generated UUID);
* replace semantics: instruction containing "replace" keeps ONLY the new
  panel and re-points layouts to it (first slot geometry);
* NEEDS_CLARIFICATION path for non-financial instructions (including
  whitespace-only instructions, which strip to empty AFTER the length
  constraint), and the safety-limit fallback when the merged draft would
  exceed the 24-panel cap;
* 422 matrix for the request model (instruction bounds, unknown fields,
  invalid current_definition — validated with the same strict definition
  contract), 401/403/405 envelopes.
"""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from db import create_user, delete_user_account, init_db
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

_DRAFTS = "/api/web/v1/dashboard-drafts"
_UNAUTH = {"error": {"code": "UNAUTHENTICATED",
                     "message": "Authentication required", "details": None}}
_CSRF_INVALID = {"error": {"code": "CSRF_INVALID",
                           "message": "CSRF token is missing or invalid",
                           "details": None}}
_METHOD_405 = {"error": {"code": "METHOD_NOT_ALLOWED",
                         "message": "Method not allowed", "details": None}}

_DRAFT_KEYS = {"status", "definition_json", "explanation", "warnings",
               "question", "diff"}
_READY_EXPLANATION = "Prepared a validated spending-by-month panel for review."
_READY_WARNING = "Review the draft before saving it."
_CLARIFY_EXPLANATION = "Choose the financial measure for the new dashboard panel."
_CLARIFY_QUESTION = "Would you like a spending-by-month panel?"


def _panel(**over):
    panel = {"id": str(uuid.uuid4()), "title": "P", "visualization": "KPI",
             "format": "AUTO",
             "query": {"dataset": "EXPENSES", "metric": "expense.total"}}
    panel["query"].update(over.pop("query", {}))
    panel.update(over)
    return panel


def _user(tag: str) -> int:
    username = f"dashdraft_w6_{tag}_{uuid.uuid4().hex[:10]}"
    return create_user(username, f"{username}@example.test",
                       hash_password("password123"), f"DashDraft {tag}")


def _username(user_id: int) -> str:
    import db as _db
    with _db.get_session() as session:
        return session.query(_db.User).filter(
            _db.User.id == user_id).first().username


def _client_for(username: str) -> tuple[TestClient, str]:
    store = DesktopSessionStore(startup_secret="dashdraft-w6-secret")
    client = TestClient(create_app(session_store=store, assets_root=_tmp_root()))
    client.post("/api/web/v1/session/exchange",
                json={"secret": "dashdraft-w6-secret"})
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200, login.text
    return client, login.json()["csrf_token"]


def _tmp_root() -> Path:
    import tempfile
    return Path(tempfile.gettempdir())


@pytest.fixture()
def session_setup():
    init_db()
    user_id = _user("main")
    client, csrf = _client_for(_username(user_id))
    try:
        yield client, csrf
    finally:
        client.close()
        delete_user_account(user_id)


def _draft(client: TestClient, csrf: str, instruction: str,
           current_definition=None):
    body = {"instruction": instruction}
    if current_definition is not None:
        body["current_definition"] = current_definition
    return client.post(_DRAFTS, json=body, headers={"X-CSRF-Token": csrf})


def _expected_spending_panel(panel_id: str) -> dict:
    return {
        "id": panel_id,
        "title": "Spending by month",
        "visualization": "Line",
        "format": "CURRENCY",
        "query": {
            "dataset": "EXPENSES",
            "metric": "expense.total",
            "dimensions": ["month"],
            "filters": [],
            "period": {"mode": "DASHBOARD"},
            "comparison": "NONE",
            "sort": [],
            "limit": 100,
        },
    }


# ── READY path ────────────────────────────────────────────────────────────────

def test_spend_instruction_returns_the_full_ready_draft(session_setup):
    client, csrf = session_setup
    response = _draft(client, csrf, "Show me my spend")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == _DRAFT_KEYS
    assert body["status"] == "READY"
    assert body["explanation"] == _READY_EXPLANATION
    assert body["warnings"] == [_READY_WARNING]
    assert body["question"] is None
    assert set(body["diff"]) == {"added_panel_id", "replaced"}
    assert body["diff"]["replaced"] is False
    uuid.UUID(body["diff"]["added_panel_id"])
    # Default current definition: schema_version 1, panels [].
    assert body["definition_json"] == {
        "schema_version": 1,
        "panels": [_expected_spending_panel(body["diff"]["added_panel_id"])],
    }


def test_financial_keyword_matrix_all_yield_the_same_ready_shape(session_setup):
    client, csrf = session_setup
    for instruction in ("add an expense panel", "BUDGET overview please",
                        "SPEND by month", "how do I spend less?"):
        response = _draft(client, csrf, instruction)
        assert response.status_code == 200, instruction
        body = response.json()
        assert body["status"] == "READY", instruction
        assert body["explanation"] == _READY_EXPLANATION, instruction
        assert body["definition_json"]["panels"] == [
            _expected_spending_panel(body["diff"]["added_panel_id"])], instruction


def test_ready_draft_appends_to_the_current_definition(session_setup):
    client, csrf = session_setup
    keep = _panel(title="Keep me")
    response = _draft(client, csrf, "spend trends",
                      current_definition={"schema_version": 1,
                                          "panels": [keep]})
    assert response.status_code == 200
    body = response.json()
    assert body["diff"]["replaced"] is False
    panels = body["definition_json"]["panels"]
    assert [p["id"] for p in panels] == [keep["id"],
                                         body["diff"]["added_panel_id"]]
    assert panels[0]["title"] == "Keep me"
    assert panels[1] == _expected_spending_panel(panels[1]["id"])


def test_replace_instruction_keeps_only_the_new_panel_and_remaps_layouts(session_setup):
    client, csrf = session_setup
    keep1, keep2 = _panel(title="Keep1"), _panel(title="Keep2")
    current = {
        "schema_version": 1,
        "panels": [keep1, keep2],
        "layouts": {"desktop": [
            {"i": keep1["id"], "x": 0, "y": 2, "w": 6, "h": 2},
            {"i": keep2["id"], "x": 6, "y": 2, "w": 6, "h": 4},
        ]},
    }
    response = _draft(client, csrf, "replace my spend chart",
                      current_definition=current)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "READY"
    assert body["diff"] == {"added_panel_id": body["definition_json"]["panels"][0]["id"],
                            "replaced": True}
    panels = body["definition_json"]["panels"]
    assert len(panels) == 1
    assert panels[0] == _expected_spending_panel(panels[0]["id"])
    # Layouts collapse to the FIRST slot's geometry, re-pointed at the new
    # id; the canonical validator fills the missing breakpoints with [].
    assert body["definition_json"]["layouts"] == {
        "desktop": [{"i": panels[0]["id"], "x": 0, "y": 2, "w": 6, "h": 2}],
        "tablet": [], "mobile": []}


def test_replace_on_an_empty_current_still_reports_replaced(session_setup):
    client, csrf = session_setup
    response = _draft(client, csrf, "replace with spend")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "READY"
    assert body["diff"]["replaced"] is True
    assert len(body["definition_json"]["panels"]) == 1


# ── NEEDS_CLARIFICATION path ──────────────────────────────────────────────────

def test_non_financial_instruction_asks_the_clarification_question(session_setup):
    client, csrf = session_setup
    response = _draft(client, csrf, "hello there")
    assert response.status_code == 200
    assert response.json() == {
        "status": "NEEDS_CLARIFICATION",
        "definition_json": None,
        "explanation": _CLARIFY_EXPLANATION,
        "warnings": [],
        "question": _CLARIFY_QUESTION,
        "diff": None,
    }


def test_whitespace_only_instruction_strips_to_empty_then_clarifies(session_setup):
    client, csrf = session_setup
    # "   " passes min_length=1 (length is checked before the strip validator)
    # and then behaves exactly like a non-financial instruction.
    response = _draft(client, csrf, "   ")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "NEEDS_CLARIFICATION"
    assert body["explanation"] == _CLARIFY_EXPLANATION
    assert body["question"] == _CLARIFY_QUESTION


def test_full_current_definition_falls_back_to_a_safety_clarification(session_setup):
    client, csrf = session_setup
    current = {"schema_version": 1, "panels": [_panel() for _ in range(24)]}
    response = _draft(client, csrf, "show spend", current_definition=current)
    assert response.status_code == 200
    assert response.json() == {
        "status": "NEEDS_CLARIFICATION",
        "definition_json": None,
        "explanation": "The draft would exceed a dashboard safety limit.",
        "warnings": ["dashboard definitions support at most 24 panels"],
        "question": "Would you like to replace an existing panel instead?",
        "diff": {"added_panel_id": response.json()["diff"]["added_panel_id"]},
    }
    uuid.UUID(response.json()["diff"]["added_panel_id"])
    # The fallback diff carries ONLY the added panel id (no "replaced" key).
    assert set(response.json()["diff"]) == {"added_panel_id"}


# ── Request-model 422 matrix ──────────────────────────────────────────────────

def test_instruction_length_bounds_are_enforced(session_setup):
    client, csrf = session_setup
    empty = _draft(client, csrf, "")
    assert empty.status_code == 422
    detail = empty.json()["error"]["details"][0]
    assert detail["loc"] == ["body", "instruction"]
    assert detail["type"] == "string_too_short"
    assert detail["msg"] == "String should have at least 1 character"

    long = _draft(client, csrf, "x" * 4001)
    assert long.status_code == 422
    detail = long.json()["error"]["details"][0]
    assert detail["loc"] == ["body", "instruction"]
    assert detail["type"] == "string_too_long"
    assert detail["msg"] == "String should have at most 4000 characters"

    boundary = _draft(client, csrf, "x" * 4000)
    assert boundary.status_code == 200


def test_unknown_request_fields_are_forbidden(session_setup):
    client, csrf = session_setup
    response = client.post(_DRAFTS, json={"instruction": "spend", "bogus": 1},
                           headers={"X-CSRF-Token": csrf})
    assert response.status_code == 422
    detail = response.json()["error"]["details"][0]
    assert detail["loc"] == ["body", "bogus"]
    assert detail["type"] == "extra_forbidden"
    assert detail["msg"] == "Extra inputs are not permitted"


def test_current_definition_is_validated_with_the_strict_contract(session_setup):
    client, csrf = session_setup
    cases = [
        ({"schema_version": 9, "panels": []},
         "value_error", "Value error, unsupported dashboard schema version"),
        ([1], "dict_type", "Input should be a valid dictionary"),
        ({"schema_version": 1, "panels": [_panel()],
          "layouts": {"desktop": [{"i": str(uuid.uuid4()), "x": 0, "y": 0,
                                   "w": 4, "h": 2}]}},
         "value_error", "Value error, layout references an unknown or duplicate panel"),
    ]
    for definition, error_type, message in cases:
        response = _draft(client, csrf, "spend", current_definition=definition)
        assert response.status_code == 422, definition
        error = response.json()["error"]
        assert error["code"] == "VALIDATION_ERROR", definition
        detail = error["details"][0]
        assert detail["loc"] == ["body", "current_definition"], definition
        assert detail["type"] == error_type, definition
        assert detail["msg"] == message, definition


# ── Auth / CSRF / wrong-method ────────────────────────────────────────────────

def test_drafts_requires_session_and_csrf_envelopes(tmp_path: Path):
    init_db()
    store = DesktopSessionStore(startup_secret="dashdraft-w6-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    client.post("/api/web/v1/session/exchange",
                json={"secret": "dashdraft-w6-secret"})
    try:
        unauth = client.post(_DRAFTS, json={"instruction": "spend"})
        assert unauth.status_code == 401
        assert unauth.json() == _UNAUTH

        user_id = _user("csrf")
        try:
            client, csrf = _client_for(_username(user_id))
            try:
                no_csrf = client.post(_DRAFTS, json={"instruction": "spend"})
                assert no_csrf.status_code == 403
                assert no_csrf.json() == _CSRF_INVALID
                bad_csrf = client.post(_DRAFTS, json={"instruction": "spend"},
                                       headers={"X-CSRF-Token": "wrong"})
                assert bad_csrf.status_code == 403
                assert bad_csrf.json() == _CSRF_INVALID
                ok = client.post(_DRAFTS, json={"instruction": "spend"},
                                 headers={"X-CSRF-Token": csrf})
                assert ok.status_code == 200
            finally:
                client.close()
        finally:
            delete_user_account(user_id)
    finally:
        client.close()


def test_get_dashboard_drafts_is_method_not_allowed(session_setup):
    client, csrf = session_setup
    response = client.get(_DRAFTS)
    assert response.status_code == 405
    assert response.json() == _METHOD_405


# ── Determinism ───────────────────────────────────────────────────────────────

def test_drafts_are_deterministic_apart_from_the_generated_uuid(session_setup):
    client, csrf = session_setup
    first = _draft(client, csrf, "spend").json()
    second = _draft(client, csrf, "spend").json()
    first["diff"]["added_panel_id"] = second["diff"]["added_panel_id"] = "X"
    first["definition_json"]["panels"][0]["id"] = \
        second["definition_json"]["panels"][0]["id"] = "X"
    assert first == second
