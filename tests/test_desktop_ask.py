"""Wave 8-C — the desktop web Ask surface (POST /api/web/v1/ask + /ask/apply).

Reference contract is the MOBILE wire (api.py:339 /api/v2/ask and :371
/api/v2/ask/apply), NOT the legacy chat page:

* Deterministic-FIRST via ai.orchestrator.try_deterministic — mutation
  proposals (A7, never executed server-side) and fast-route tool answers
  computed against THIS user's data. The LLM is never engaged for the
  deterministic surface (settings={} exactly like mobile).
* Questions the deterministic surface cannot answer report
  ``requires_local_model=true`` honestly. DESKTOP DELTA (justified): when a
  provider is actually usable from the user's stored AI settings, the full
  orchestrator answers instead — local parity with app_pages/ask.py, which
  has always allowed API providers, under the Wave 8-B disclosure posture
  (AI-01 sanitizer modes are provider-aware inside the orchestrator). With
  NO usable provider the mobile shape is mirrored exactly.
* Apply mirrors api.py apply EXACTLY: rate-capped at
  MAX_AGENT_MUTATIONS_PER_DAY per rolling 24h (429), budget_change-only
  (422), amounts above the confirm threshold require confirmed=true
  (200 requires_confirmation), every field re-validated in
  services.commands.set_budget (CommandError -> 400 PROPOSAL_INVALID) and
  the agent-mutation counter records after each real application.
  DESKTOP DELTA (NJO-11): the period and the proposal's revision (If-Match)
  are required, a stale revision is 409 PROPOSAL_REVISION_CONFLICT.
  DESKTOP DELTA (family law): the mutation accepts an optional
  Idempotency-Key honored through the ONE shared durable-idempotency
  engine (services.idempotency) — a keyed retry replays byte-identically
  WITHOUT a second write or a second agent-mutation tick; key reuse with a
  different payload is 409 IDEMPOTENCY_KEY_REUSED.
* Every outbound string passes the ai.safety boundary (credentials/paths/
  emails redacted, newlines collapsed, length capped) and tool results /
  proposals are structurally sanitized (ai.safety.sanitize_tool_result,
  local display mode — the browser renders text, never HTML).

Layering: the route module holds no sessions and no ORM references. Ask
delegates to ai.orchestrator (the owning service for ask — the same layer
api.py calls); apply delegates to services.commands (the owning command
service) with the idempotency claim riding the shared engine, whose only
persistence is through the existing db helpers. LLM-path tests stub at the
established seam (llm.requests.post) — the suite NEVER hits the network
and NEVER loads a model.
"""

import json
import sys
import uuid
from datetime import date, datetime

import pytest

import llm
from auth import hash_password
from db import (add_budget, add_expense, delete_user_account, get_budgets,
                get_expenses, get_settings, get_user_by_username, init_db, save_settings,
                username_exists)

DAY = date.today()
THIS_YEAR, THIS_MONTH = DAY.year, DAY.month
PERIOD = {"year": THIS_YEAR, "month": THIS_MONTH}


def _budget_rows(user_id: int) -> list[dict]:
    rows = get_budgets(user_id)
    if rows is None:
        return []
    if hasattr(rows, "to_dict"):
        return list(rows.to_dict("records"))
    return list(rows)


def create_user_row(username: str) -> int:
    if username_exists(username):
        delete_user_account(get_user_by_username(username)["id"])
    from db import create_user
    return create_user(username, f"{username}@example.test",
                       hash_password("password123"), f"Ask {username}")


def _web_session_user(tmp_path, label: str):
    """Real-app session bootstrap (tests/test_desktop_api.py pattern):
    startup secret -> exchange -> login -> (client, csrf_token, user_id)."""
    init_db()
    username = f"desktop_ask_{label}_{uuid.uuid4().hex[:10]}"
    user_id = create_user_row(username)
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    from fastapi.testclient import TestClient
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], int(user_id)


def _ask(client, question: str, csrf: str | None = None):
    headers = {"X-CSRF-Token": csrf} if csrf else {}
    return client.post("/api/web/v1/ask", json={"question": question},
                       headers=headers)


def _revision(user_id: int, category: str) -> str:
    from services.budget_commands import budget_target
    return budget_target(user_id, category=category, year=THIS_YEAR,
                         month=THIS_MONTH)[1]


def _apply(client, body: dict, csrf: str | None = None, key: str | None = None,
           revision: str | None = None):
    headers = {}
    if revision:
        headers["If-Match"] = revision
    if csrf:
        headers["X-CSRF-Token"] = csrf
    if key:
        headers["Idempotency-Key"] = key
    return client.post("/api/web/v1/ask/apply", json=body, headers=headers)


def _seed_expense(user_id: int, amount: float, description: str = "Lidl",
                  category: str = "Groceries") -> None:
    add_expense(user_id, {"date": DAY, "category": category, "subcategory": "",
                          "description": description, "amount": amount,
                          "currency": "EUR", "amount_eur": amount,
                          "recurring": False})


# ── Auth / CSRF / method matrix ──────────────────────────────────────────────

def test_ask_and_apply_require_auth(tmp_path) -> None:
    client, _csrf, _uid = _web_session_user(tmp_path, "auth")
    # A cookie-less client (no session at all) is 401, envelope-shaped.
    client.cookies.clear()
    assert client.post("/api/web/v1/ask", json={"question": "hi"}).status_code == 401
    assert client.post("/api/web/v1/ask/apply", json={"type": "budget_change"}).status_code == 401
    unauth = client.post("/api/web/v1/ask", json={"question": "hi"})
    assert unauth.json() == {"error": {"code": "UNAUTHENTICATED",
                                       "message": "Authentication required",
                                       "details": None}}


def test_ask_and_apply_require_csrf(tmp_path) -> None:
    client, _csrf, uid = _web_session_user(tmp_path, "csrf")
    missing = _ask(client, "How much did I spend this month?")
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_INVALID"
    missing_apply = _apply(client, {"type": "budget_change", "confirmed": True})
    assert missing_apply.status_code == 403
    assert missing_apply.json()["error"]["code"] == "CSRF_INVALID"


def test_ask_rejects_get_with_method_not_allowed(tmp_path) -> None:
    client, _csrf, _uid = _web_session_user(tmp_path, "405")
    response = client.get("/api/web/v1/ask")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


# ── Deterministic surface (mobile parity) ────────────────────────────────────

def test_deterministic_spending_answer_over_own_data(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "spend")
    _seed_expense(uid, 40.0, "Lidl")
    _seed_expense(uid, 10.0, "BVG", "Transport")
    response = _ask(client, "How much did I spend this month?", csrf)
    assert response.status_code == 200
    body = response.json()
    assert body["requires_local_model"] is False
    assert body["answer"] and "€50.00" in body["answer"]
    assert body["proposal"] is None
    tcs = body["tool_calls"]
    assert tcs and tcs[0]["tool"] == "aggregate_spending"
    assert abs(float(tcs[0]["result"]["total_eur"]) - 50.0) < 0.01
    # Ask is a READ: nothing in the database moved.
    assert _budget_rows(uid) == []


def test_proposal_is_returned_never_executed(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "proposal")
    before = _budget_rows(uid)
    response = _ask(client, "Set my Dining Out budget to 350", csrf)
    assert response.status_code == 200
    body = response.json()
    prop = body["proposal"]
    assert prop and prop["type"] == "budget_change"
    assert prop["requires_confirmation"] is True
    assert prop["category"] == "Dining Out"
    assert float(prop["amount_eur"]) == 350.0
    assert body["requires_local_model"] is False
    # Nothing was written by ASK — apply is the only writer.
    assert _budget_rows(uid) == before


def test_planner_question_without_provider_reports_requires_local_model(
        tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "noprov")
    save_settings(uid, {"ai_provider": "none"})
    response = _ask(client, "What mindset should I have about money?", csrf)
    assert response.status_code == 200
    assert response.json() == {
        "answer": None, "tool_calls": [], "proposal": None, "change": None,
        "error": None,
        "diagnostic": None,
        "requires_local_model": True,
        "message": response.json()["message"],
    }
    assert response.json()["message"], "the honest signal carries a helpful message"
    assert "Settings" in response.json()["message"] or "settings" in response.json()["message"]


def test_local_provider_with_missing_runtime_reports_requires_local_model(
        tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "localdiag")
    save_settings(uid, {"ai_provider": "local",
                        "ai_local_model": "Z:/definitely/missing/model.gguf"})
    response = _ask(client, "What mindset should I have about money?", csrf)
    body = response.json()
    assert body["requires_local_model"] is True
    assert body["answer"] is None and body["tool_calls"] == []
    assert body["message"], "the runtime diagnostic reaches the message"


def test_ask_says_that_the_local_model_cannot_be_loaded(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    client, csrf, uid = _web_session_user(tmp_path, "loadfail")
    _seed_expense(uid, 25.0, "Cafe", "Dining Out")
    path = tmp_path / "private-folder" / "model.gguf"
    path.parent.mkdir()
    path.write_bytes(b"GGUF")
    save_settings(uid, {"ai_provider": "local", "ai_local_model": str(path)})

    def refuse(**kwargs):
        raise ValueError(f"Failed to load model from file: {kwargs['model_path']}")

    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=refuse))
    monkeypatch.setattr(llm, "_local_cache", ())
    response = _ask(client, "What mindset should I have about money?", csrf)
    body = response.json()
    assert "could not be loaded" in body["error"] and "context size" in body["error"]
    assert "ephras" not in body["error"]
    assert (body["answer"], body["tool_calls"]) == (None, [])
    assert "private-folder" not in response.text and "model.gguf" not in response.text
    # A question that needs no model still gets its answer.
    assert "25.00" in _ask(client, "How much did I spend this month?", csrf).json()["answer"]


def test_ask_says_why_the_ai_provider_did_not_answer(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    from crypto import encrypt_str
    client, csrf, uid = _web_session_user(tmp_path, "badkey")
    save_settings(uid, {"ai_provider": "api", "ai_api_kind": "openai_compatible",
                        "ai_api_base": "https://stub.invalid/v1",
                        "ai_api_model": "stub-model",
                        "ai_api_key_enc": encrypt_str("sk-test-key-1234567890")})

    def refused(*_args, **_kwargs):
        raise llm.requests.exceptions.HTTPError(response=SimpleNamespace(status_code=401))

    monkeypatch.setattr(llm.requests, "post", refused)
    body = _ask(client, "What mindset should I have about money?", csrf).json()
    assert body["error"].startswith("The API key was rejected")


def test_planner_question_with_api_provider_answers_off_the_stubbed_llm(
        tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "apillm")
    from crypto import encrypt_str
    save_settings(uid, {"ai_provider": "api", "ai_api_kind": "openai_compatible",
                        "ai_api_base": "https://stub.invalid/v1",
                        "ai_api_model": "stub-model",
                        "ai_api_key_enc": encrypt_str("sk-test-key-1234567890")})
    _seed_expense(uid, 25.0, "Stubbed cafe", "Dining Out")

    def _fake_post(url, **_kwargs):
        assert url.startswith("https://stub.invalid/v1/"), url
        planner_call = json.dumps({"tool": "aggregate_spending",
                                   "arguments": {"year": THIS_YEAR,
                                                 "month": THIS_MONTH}})
        responses = [planner_call, json.dumps({"tool": "__answer__"}),
                     "Stubbed answer: you spent €25.00 this month."]
        body_text = responses[_fake_post.calls]
        _fake_post.calls += 1
        from types import SimpleNamespace
        return SimpleNamespace(status_code=200, headers={},
                               raise_for_status=lambda: None,
                               json=lambda: {"choices": [
                                   {"message": {"content": body_text}}]})

    _fake_post.calls = 0
    monkeypatch.setattr(llm.requests, "post", _fake_post)
    response = _ask(client, "What mindset should I have about money?", csrf)
    assert response.status_code == 200
    body = response.json()
    assert body["requires_local_model"] is False
    assert body["answer"] == "Stubbed answer: you spent €25.00 this month."
    assert _fake_post.calls >= 2, "the planner and the composer both ran"
    assert _budget_rows(uid) == []


def test_the_model_gets_the_redacted_chat_history(tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "history")
    from crypto import encrypt_str
    save_settings(uid, {"ai_provider": "api", "ai_api_kind": "openai_compatible",
                        "ai_api_base": "https://stub.invalid/v1",
                        "ai_api_model": "stub-model",
                        "ai_api_key_enc": encrypt_str("sk-test-key-1234567890")})
    prompts = []

    def _fake_post(_url, **kwargs):
        from types import SimpleNamespace
        prompts.append(json.dumps(kwargs))
        return SimpleNamespace(
            status_code=200, headers={}, raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {
                "content": json.dumps({"tool": "__answer__"})}}]})

    monkeypatch.setattr(llm.requests, "post", _fake_post)
    history = [{"role": "user", "content": "Is my car goal realistic?"},
               {"role": "assistant", "content": "Yes, says someone@example.test."}]
    response = client.post(
        "/api/web/v1/ask", headers={"X-CSRF-Token": csrf},
        json={"question": "What mindset should I have about it?", "history": history})
    assert response.status_code == 200, response.text
    assert "Is my car goal realistic?" in prompts[0]
    assert "someone@example.test" not in "".join(prompts)
    too_long = client.post(
        "/api/web/v1/ask", headers={"X-CSRF-Token": csrf},
        json={"question": "Hi", "history": history * 3})
    assert too_long.status_code == 422


@pytest.mark.parametrize("question, chart_type, recipe, label", [
    ("Show my category breakdown chart", "pie", "category_spending", "Groceries"),
    ("Show my top merchant breakdown chart", "bar", "top_merchants", "Lidl"),
    ("Show my spending trend chart", "line", "spending_trend",
     f"{THIS_YEAR}-{THIS_MONTH:02d}"),
])
def test_a_chart_answer_can_be_saved_to_home(
        tmp_path, question, chart_type, recipe, label) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "chart")
    _seed_expense(uid, 40.0)
    body = _ask(client, question, csrf).json()
    chart = next(call["chart"] for call in body["tool_calls"] if call["chart"])
    assert (chart["type"], chart["recipe"]) == (chart_type, recipe)
    assert {"label": label, "amount_eur": 40.0} in chart["rows"]
    saved = client.post(
        "/api/web/v1/home/panels", headers={"X-CSRF-Token": csrf},
        json={"title": chart["title"], "recipe": recipe,
              "visualization": chart_type, "limit": chart["limit"]})
    assert saved.status_code == 200, saved.text


def test_an_expense_without_a_category_counts(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "nocat")
    _seed_expense(uid, 9.0)
    _seed_expense(uid, 2.0, category=None)
    total = _ask(client, "How much did I spend this month?", csrf).json()
    assert total["tool_calls"][0]["result"]["total_eur"] == 11.0
    body = _ask(client, "Show my spending by category as a chart", csrf).json()
    assert body["tool_calls"][0]["chart"]["rows"] == [
        {"label": "Groceries", "amount_eur": 9.0},
        {"label": "Uncategorized", "amount_eur": 2.0}]


def test_malicious_question_is_sanitized_in_the_answer_payload(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "xss")
    response = _ask(
        client,
        "<script>alert('xss')</script> How much did I spend this month?",
        csrf)
    assert response.status_code == 200
    body = response.json()
    assert body["requires_local_model"] is False
    raw = json.dumps(body)
    assert "<script" not in raw
    assert "alert(" not in raw
    assert body["answer"] and "\n" not in body["answer"]
    if body["tool_calls"]:
        assert "\n" not in json.dumps(body["tool_calls"])


def test_answers_are_scoped_to_the_calling_user(tmp_path) -> None:
    client_a, csrf_a, uid_a = _web_session_user(tmp_path, "iso-a")
    _seed_expense(uid_a, 60.0, "A only", "Groceries")
    response_a = _ask(client_a, "How much did I spend this month?", csrf_a)
    total_a = response_a.json()["tool_calls"][0]["result"]["total_eur"]
    assert abs(float(total_a) - 60.0) < 0.01
    client_b, csrf_b, _uid_b = _web_session_user(tmp_path, "iso-b")
    response = _ask(client_b, "How much did I spend this month?", csrf_b)
    assert response.status_code == 200
    result_b = response.json()["tool_calls"][0]["result"]
    assert abs(float(result_b["total_eur"])) < 0.005
    assert result_b["breakdown"] == {}, "user A's expenses never leak into B"


# ── Apply (mobile-mirroring mutation, desktop idempotency law) ───────────────

def test_apply_small_confirmed_amount_applies_via_the_owning_service(
        tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applyok")
    response = _apply(client, {"type": "budget_change", "category": "Dining Out",
                               "amount_eur": 120.0, **PERIOD, "confirmed": True},
                      csrf, revision=_revision(uid, "Dining Out"))
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] is True and body["requires_confirmation"] is False
    assert isinstance(body["revision"], int)
    assert body["affected_ids"] == [f"{THIS_YEAR}-{THIS_MONTH:02d}:Dining Out"]
    rows = _budget_rows(uid)
    assert any(float(rec.get("budgeted_eur") or 0) == 120.0 for rec in rows)
    counts = (get_settings(uid) or {}).get("agent_call_counts") or []
    assert len(counts) == 1, "exactly one agent mutation recorded"


def test_apply_large_amount_requires_confirmation_first(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applybig")
    response = _apply(client, {"type": "budget_change", "category": "Groceries",
                               "amount_eur": 5000.0, **PERIOD, "confirmed": False}, csrf)
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] is False and body["requires_confirmation"] is True
    assert float(body["threshold_eur"]) > 0
    assert _budget_rows(uid) == []
    counts = (get_settings(uid) or {}).get("agent_call_counts") or []
    assert counts == [], "no agent mutation recorded for a declined apply"


def test_apply_unknown_category_is_proposal_invalid(tmp_path) -> None:
    client, csrf, _uid = _web_session_user(tmp_path, "applycat")
    response = _apply(client, {"type": "budget_change",
                               "category": "Nonexistent Cat",
                               "amount_eur": 10.0, **PERIOD, "confirmed": True}, csrf)
    assert response.status_code == 400
    err = response.json()["error"]
    assert err["code"] == "PROPOSAL_INVALID"
    assert "nonexistent cat" in err["message"].lower()


def test_apply_unsupported_type_is_422(tmp_path) -> None:
    client, csrf, _uid = _web_session_user(tmp_path, "applytype")
    response = _apply(client, {"type": "delete_everything", "confirmed": True},
                      csrf)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "UNSUPPORTED_PROPOSAL_TYPE"


def test_apply_is_rate_limited(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applyrate")
    save_settings(uid, {"agent_call_counts": [
        datetime.utcnow().isoformat() for _ in range(20)]})
    response = _apply(client, {"type": "budget_change", "category": "Dining Out",
                               "amount_eur": 50.0, **PERIOD, "confirmed": True},
                      csrf, revision=_revision(uid, "Dining Out"))
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "AGENT_MUTATION_RATE_LIMITED"


def test_apply_idempotent_key_replays_without_a_second_write(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applyidem")
    body = {"type": "budget_change", "category": "Dining Out",
            "amount_eur": 80.0, **PERIOD, "confirmed": True}
    revision = _revision(uid, "Dining Out")
    first = _apply(client, body, csrf, key="ask-apply-1", revision=revision)
    assert first.status_code == 200 and first.json()["applied"] is True
    second = _apply(client, body, csrf, key="ask-apply-1", revision=revision)
    assert second.status_code == 200
    assert second.json() == first.json(), "a keyed retry replays byte-identically"
    counts = (get_settings(uid) or {}).get("agent_call_counts") or []
    assert len(counts) == 1, "the replay does not re-tick the agent counter"
    rows = [rec for rec in _budget_rows(uid)
            if float(rec.get("budgeted_eur") or 0) == 80.0]
    assert len(rows) == 1


def test_apply_key_reuse_with_different_payload_conflicts(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applyconflict")
    first = _apply(client, {"type": "budget_change", "category": "Dining Out",
                            "amount_eur": 30.0, **PERIOD, "confirmed": True},
                   csrf, key="ask-apply-2",
                   revision=_revision(uid, "Dining Out"))
    assert first.status_code == 200
    second = _apply(client, {"type": "budget_change", "category": "Groceries",
                             "amount_eur": 30.0, **PERIOD, "confirmed": True},
                    csrf, key="ask-apply-2",
                    revision=_revision(uid, "Groceries"))
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    # The conflicted attempt wrote nothing.
    rows = [rec for rec in _budget_rows(uid)
            if rec.get("category") == "Groceries"]
    assert rows == []


def test_apply_without_key_writes_directly_like_mobile(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "applynokey")
    response = _apply(client, {"type": "budget_change", "category": "Travel",
                               "amount_eur": 200.0, **PERIOD, "confirmed": True},
                      csrf, revision=_revision(uid, "Travel"))
    assert response.status_code == 200
    assert response.json()["applied"] is True
    assert any(float(rec.get("budgeted_eur") or 0) == 200.0
               for rec in _budget_rows(uid))


def test_proposal_period_pins_apply_to_that_period(tmp_path) -> None:
    """The proposal pins year/month NOW (L3); apply honors the pinned period.
    The apply body carries the pinned FIELDS only — echoing the whole
    proposal dict is a 422 (extra="forbid", the desktop family contract)."""
    client, csrf, uid = _web_session_user(tmp_path, "applyperiod")
    asked = _ask(client, "Set my Dining Out budget to 150", csrf)
    prop = asked.json()["proposal"]
    assert prop["year"] == THIS_YEAR and prop["month"] == THIS_MONTH
    body = {"type": prop["type"], "category": prop["category"],
            "amount_eur": prop["amount_eur"], "year": prop["year"],
            "month": prop["month"], "confirmed": True}
    response = _apply(client, body, csrf, revision=prop["revision"])
    assert response.status_code == 200
    assert response.json()["affected_ids"] == [
        f"{prop['year']}-{prop['month']:02d}:Dining Out"]
    echo = _apply(client, {**prop, "confirmed": True}, csrf)
    assert echo.status_code == 422
    rows = [rec for rec in _budget_rows(uid)
            if rec.get("category") == "Dining Out"]
    assert rows, "the applied budget exists for the pinned period"


# ── NJO-11: replay at the cap, revision checks, read-only Ask ────────────────

def _change(amount: float = 80.0, category: str = "Dining Out") -> dict:
    return {"type": "budget_change", "category": category,
            "amount_eur": amount, **PERIOD, "confirmed": True}


def _ticks(user_id: int) -> int:
    return len((get_settings(user_id) or {}).get("agent_call_counts") or [])


def test_completed_key_replays_at_the_cap_and_a_fresh_one_is_limited(
        tmp_path, monkeypatch) -> None:
    from services import commands
    monkeypatch.setattr(commands, "MAX_AGENT_MUTATIONS_PER_DAY", 1)
    client, csrf, uid = _web_session_user(tmp_path, "cap1")
    revision = _revision(uid, "Dining Out")
    first = _apply(client, _change(), csrf, key="k1", revision=revision)
    assert first.status_code == 200
    # The write moved the revision and used the whole quota. The retry sends
    # the old revision, as a client with a lost response does.
    replay = _apply(client, _change(), csrf, key="k1", revision=revision)
    assert (replay.status_code, replay.json()) == (200, first.json())
    fresh = _apply(client, _change(90.0), csrf, key="k2",
                   revision=_revision(uid, "Dining Out"))
    assert fresh.status_code == 429
    assert _ticks(uid) == 1
    assert [row["budgeted_eur"] for row in _budget_rows(uid)] == [80.0]
    # The rejected claim was rolled back: the key works once quota is free.
    save_settings(uid, {"agent_call_counts": []})
    again = _apply(client, _change(90.0), csrf, key="k2",
                   revision=_revision(uid, "Dining Out"))
    assert again.status_code == 200


def test_stale_or_missing_revision_writes_nothing(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "stale")
    prop = _ask(client, "Set my Dining Out budget to 80", csrf).json()["proposal"]
    assert prop["current_eur"] is None
    missing = _apply(client, _change(), csrf, key="k1")
    assert missing.status_code == 428
    assert missing.json()["error"]["code"] == "PROPOSAL_REVISION_REQUIRED"
    # An unrelated write does not make the proposal stale, the same budget does.
    add_budget(uid, {**PERIOD, "category": "Groceries", "budgeted_eur": 10.0})
    assert _revision(uid, "Dining Out") == prop["revision"]
    add_budget(uid, {**PERIOD, "category": "Dining Out", "budgeted_eur": 55.0})
    stale = _apply(client, _change(), csrf, key="k1", revision=prop["revision"])
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "PROPOSAL_REVISION_CONFLICT"
    assert {row["category"]: row["budgeted_eur"] for row in _budget_rows(uid)} \
        == {"Groceries": 10.0, "Dining Out": 55.0}
    assert _ticks(uid) == 0
    renewed = _ask(client, "Set my Dining Out budget to 80", csrf).json()["proposal"]
    assert renewed["current_eur"] == 55.0
    assert _apply(client, _change(), csrf, key="k1",
                  revision=renewed["revision"]).status_code == 200


def test_apply_requires_the_displayed_period(tmp_path) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "period")
    body = {key: value for key, value in _change().items() if key != "month"}
    response = _apply(client, body, csrf, revision=_revision(uid, "Dining Out"))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PROPOSAL_INVALID"
    assert _budget_rows(uid) == []


def test_failure_before_the_commit_leaves_nothing_behind(
        tmp_path, monkeypatch) -> None:
    from services import budget_commands, commands
    _client, _csrf, uid = _web_session_user(tmp_path, "rollback")
    args = dict(category="Dining Out", amount_eur=80.0, **PERIOD, confirmed=True,
                if_match=_revision(uid, "Dining Out"), idempotency_key="k1")

    def _broken(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(commands, "record_agent_mutation", _broken)
        with pytest.raises(OSError):
            budget_commands.apply_budget_proposal(uid, **args)
    assert _budget_rows(uid) == [] and _ticks(uid) == 0
    assert budget_commands.apply_budget_proposal(uid, **args).changed
    assert _ticks(uid) == 1


@pytest.mark.parametrize("keys, applied", [
    (["same"] * 4, 4), (["a", "b", "c", "d"], 1), ([None] * 4, 1)])
def test_parallel_applies_write_once(tmp_path, keys, applied) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from services import budget_commands
    _client, _csrf, uid = _web_session_user(tmp_path, "parallel")
    revision = _revision(uid, "Dining Out")

    def _run(key):
        try:
            return budget_commands.apply_budget_proposal(
                uid, category="Dining Out", amount_eur=80.0, **PERIOD,
                confirmed=True, if_match=revision, idempotency_key=key)
        except budget_commands.ProposalRevisionConflict:
            return None

    with ThreadPoolExecutor(4) as pool:
        results = [result for result in pool.map(_run, keys) if result]
    assert len(results) == applied and len(set(results)) == 1
    assert _ticks(uid) == 1


def test_one_users_key_and_revision_do_not_reach_another_user(tmp_path) -> None:
    client_a, csrf_a, uid_a = _web_session_user(tmp_path, "keys-a")
    client_b, csrf_b, uid_b = _web_session_user(tmp_path, "keys-b")
    for client, csrf, uid in ((client_a, csrf_a, uid_a), (client_b, csrf_b, uid_b)):
        assert _apply(client, _change(), csrf, key="shared",
                      revision=_revision(uid, "Dining Out")).status_code == 200
        assert _ticks(uid) == 1 and len(_budget_rows(uid)) == 1


def _model(monkeypatch, uid: int, *replies: dict | str) -> list[str]:
    """A stubbed API provider that gives ``replies``; returns its prompts."""
    from types import SimpleNamespace
    from crypto import encrypt_str
    save_settings(uid, {"ai_provider": "api", "ai_api_kind": "openai_compatible",
                        "ai_api_base": "https://stub.invalid/v1",
                        "ai_api_model": "stub-model",
                        "ai_api_key_enc": encrypt_str("sk-test-key-1234567890")})
    queue = [reply if isinstance(reply, str) else json.dumps(reply) for reply in replies]
    prompts: list[str] = []

    def _fake_post(_url, **kwargs):
        prompts.append(json.dumps(kwargs["json"]))
        content = queue.pop(0) if queue else "Done."
        return SimpleNamespace(status_code=200, headers={},
                               raise_for_status=lambda: None,
                               json=lambda: {"choices": [
                                   {"message": {"content": content}}]})

    monkeypatch.setattr(llm.requests, "post", _fake_post)
    return prompts


def _call(tool: str, **arguments) -> dict:
    return {"tool": tool, "arguments": arguments}


def _send(client, method: str, path: str, csrf: str, body: dict | None = None,
          key: str = "confirm-1", revision: str | None = None):
    headers = {"X-CSRF-Token": csrf, "Idempotency-Key": key}
    if revision:
        headers["If-Match"] = revision
    return client.request(method, f"/api/web/v1{path}", json=body, headers=headers)


def test_a_small_expense_is_only_offered_and_saved_by_the_user(
        tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offeradd")
    _model(monkeypatch, uid, _call(
        "add_expense", description="Lunch", amount="5", category="dining out",
        confirm=True, dry_run=False))
    response = _ask(client, "Add 5 euro for lunch", csrf)
    assert response.status_code == 200, response.text
    body = response.json()
    change = body["change"]
    assert get_expenses(uid).empty and _ticks(uid) == 0
    assert "Nothing is saved until you confirm" in body["answer"]
    assert (change["action"], change["id"], change["revision"]) == ("add_expense", None, None)
    assert change["body"] == {"description": "Lunch", "amount": 5.0, "currency": "EUR",
                              "category": "Dining Out", "subcategory": "",
                              "date": DAY.isoformat()}
    assert {"label": "Amount", "value": "5.00 EUR", "was": None} in change["fields"]

    for _ in range(2):  # the retry of a lost response saves nothing more
        saved = _send(client, "POST", "/activity/expenses", csrf, change["body"])
        assert saved.status_code == 200, saved.text
    assert list(get_expenses(uid)["amount_eur"]) == [5.0]
    undone = _send(client, "POST", "/activity/undo", csrf,
                   {"token_id": saved.json()["undo_token"]}, key="undo-1")
    assert undone.status_code == 200 and get_expenses(uid).empty


def test_an_edit_uses_a_reference_and_a_stale_offer_conflicts(
        tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offeredit")
    _seed_expense(uid, 12.0, "Lidl")
    expense_id = get_expenses(uid)["id"].iloc[0]
    prompts = _model(monkeypatch, uid, _call("search_transactions", query="Lidl"),
                     _call("update_expense", ref="E1", amount=15))
    change = _ask(client, "Change my Lidl purchase to 15", csrf).json()["change"]
    assert expense_id not in "".join(prompts), "an external provider sees no id"
    assert '\\"ref\\": \\"E1\\"' in prompts[1]
    assert (change["id"], change["body"]) == (expense_id, {"amount": 15.0})
    assert {"label": "Amount", "value": "15.00 EUR", "was": "12.00 EUR"} in change["fields"]
    assert list(get_expenses(uid)["amount_eur"]) == [12.0]

    path = f"/activity/expenses/{expense_id}"
    assert _send(client, "PATCH", path, csrf, change["body"]).status_code == 428
    saved = _send(client, "PATCH", path, csrf, change["body"], "edit-1", change["revision"])
    assert saved.status_code == 200, saved.text
    stale = _send(client, "PATCH", path, csrf, {"amount": 20}, "edit-2", change["revision"])
    assert stale.status_code == 409
    assert list(get_expenses(uid)["amount_eur"]) == [15.0]


def test_a_delete_is_offered_with_the_stored_values(tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offerdelete")
    _seed_expense(uid, 12.0, "Lidl")
    _model(monkeypatch, uid, _call("search_transactions", query="Lidl"),
           _call("delete_expense", ref="E1"))
    change = _ask(client, "Delete my Lidl purchase", csrf).json()["change"]
    assert {"label": "Description", "value": "Lidl", "was": None} in change["fields"]
    assert len(get_expenses(uid)) == 1
    deleted = _send(client, "DELETE", f"/activity/expenses/{change['id']}", csrf,
                    revision=change["revision"])
    assert deleted.status_code == 200 and get_expenses(uid).empty


def test_income_and_recurring_offers_fit_their_endpoints(tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offerother")
    from services.recurring_commands import list_recurring

    _model(monkeypatch, uid, _call("add_income", amount=300, income_type="Freelance"))
    change = _ask(client, "Add 300 euro of freelance income", csrf).json()["change"]
    saved = _send(client, "POST", "/income/entries", csrf, change["body"], "i1")
    assert saved.status_code == 200, saved.text

    _model(monkeypatch, uid, _call(
        "add_recurring_template", description="Gym", amount=30, category="Health", due_day=5))
    change = _ask(client, "Add a recurring bill for the gym, 30 euro", csrf).json()["change"]
    saved = _send(client, "POST", "/plan/recurring", csrf, change["body"], "r1")
    assert saved.status_code == 200, saved.text

    _model(monkeypatch, uid, _call("recurring_costs"),
           _call("update_recurring_template", ref="B1", amount=35))
    change = _ask(client, "Change my recurring gym bill to 35", csrf).json()["change"]
    assert list_recurring(uid)["items"][0]["amount"] == 30
    path = f"/plan/recurring/{change['id']}"
    saved = _send(client, "PATCH", path, csrf, change["body"], "r2", change["revision"])
    assert saved.status_code == 200, saved.text
    [item] = list_recurring(uid)["items"]
    assert (item["amount"], item["due_day"], item["category"]) == (35, 5, "Health")

    _model(monkeypatch, uid, _call("recurring_costs"),
           _call("delete_recurring_template", ref="B1"))
    change = _ask(client, "Remove my recurring gym bill", csrf).json()["change"]
    assert list_recurring(uid)["items"][0]["active"]
    saved = _send(client, "DELETE", path, csrf, key="r3", revision=change["revision"])
    assert saved.status_code == 200 and not list_recurring(uid)["items"][0]["active"]


@pytest.mark.parametrize("call, reason", [
    (_call("update_expense", ref="E9", amount=5), "Unknown ref"),
    (_call("update_expense", ref="E1", description="[EMAIL_REDACTED]"), "redacted"),
    (_call("update_expense", ref="E1", amount=12), "already has these values"),
    (_call("update_expense", ref="E1", amount="nan"), "finite"),
    (_call("update_expense", ref="E1", date="soon"), "soon"),
    (_call("delete_recurring_template", ref="E1"), "Unknown ref"),
    (_call("add_expense", description=" ", amount=5), "description is empty"),
    (_call("add_recurring_template", description="Gym", amount=5, category="Health",
           due_day=[1]), "due_day must be"),
    (_call("add_expense", description="Lunch", amount=5, category="Nonsense"), "Unknown category"),
    # The arguments of the mutation tools that the old page runs.
    (_call("add_expense", description="Lunch", amount_eur=5), "Missing: ['amount']"),
    (_call("link_purchase_to_goal", purchase_id="p", goal_ref="g"), "tool not allowed"),
])
def test_a_wrong_offer_goes_back_to_the_model(tmp_path, monkeypatch, call, reason) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offerwrong")
    _seed_expense(uid, 12.0, "Lidl")
    prompts = _model(monkeypatch, uid, _call("search_transactions", query="Lidl"),
                     call, {"tool": "__answer__"})
    response = _ask(client, "Please correct my last entry", csrf)
    assert response.status_code == 200, response.text
    assert response.json()["change"] is None
    assert response.json()["answer"] == "No entry was changed. Done."
    assert reason in response.json()["tool_calls"][1]["error"]
    assert "PRIOR TOOL RESULTS" in prompts[2] and "error" in prompts[2]
    assert list(get_expenses(uid)["amount_eur"]) == [12.0]


@pytest.mark.parametrize("question, answer, notice", [
    ("Delete my Lidl purchase", "Sure.", True),
    ("Yes please", "I deleted it.", True),
    ("Yes please", "Done.", True),
    ("What mindset should I have about money?", "Be patient.", False),
])
def test_an_answer_cannot_claim_a_change(
        tmp_path, monkeypatch, question, answer, notice) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "claim")
    _model(monkeypatch, uid, _call("savings_status"), {"tool": "__answer__"}, answer)
    body = _ask(client, question, csrf).json()
    assert body["change"] is None
    assert body["answer"] == ("No entry was changed. " if notice else "") + answer


def test_a_repaired_call_cannot_write_either(tmp_path, monkeypatch) -> None:
    client, csrf, uid = _web_session_user(tmp_path, "offerrepair")
    _model(monkeypatch, uid, _call("search_transactions"),  # no query: one repair
           _call("add_expense", description="Lunch", amount_eur=5, confirm=True),
           {"tool": "__answer__"})
    response = _ask(client, "Please correct my last entry", csrf)
    assert response.json()["tool_calls"][0]["error"] == "tool not allowed: add_expense"
    assert get_expenses(uid).empty and _ticks(uid) == 0


def test_the_kill_switch_stops_an_offer(tmp_path, monkeypatch) -> None:
    from ai import safety
    client, csrf, uid = _web_session_user(tmp_path, "offerkill")
    monkeypatch.setattr(safety, "ALLOWED_MUTATIONS", set())
    _model(monkeypatch, uid, _call("add_expense", description="Lunch", amount=5),
           {"tool": "__answer__"})
    body = _ask(client, "Add 5 euro for lunch", csrf).json()
    assert body["change"] is None
    assert body["tool_calls"][0]["error"] == "tool not allowed: add_expense"


@pytest.mark.parametrize("question, tool", [
    ("Delete my Lidl purchase", None), ("Please cancel my recurring gym bill", None),
    ("Add up my spending this month", "aggregate_spending"),
    ("Update me on my spending this month", "aggregate_spending"),
])
def test_a_change_request_skips_the_reports(question, tool) -> None:
    from ai.router import fast_route
    assert fast_route(question) == tool
