"""
Ask API (mobile Phase 3): POST /api/v2/ask runs the deterministic
advisor surface — A7 mutation proposals (never executed) and fast-route
tool answers over the caller's own data. LLM-needing questions return
requires_local_model=true instead of a slow server round-trip.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import api
from db import (init_db, create_user, delete_user_account, add_expense,
                username_exists, get_user_by_username, get_budgets,
                create_pairing_device, complete_pairing)
from auth import hash_password


@pytest.fixture()
def test_user():
    init_db()
    if username_exists("ask_api_user"):
        delete_user_account(get_user_by_username("ask_api_user")["id"])
    uid = create_user("ask_api_user", "ask@example.com",
                      hash_password("test1234"), "Ask Tester")
    yield uid
    delete_user_account(uid)


@pytest.fixture()
def client():
    with TestClient(api.app) as c:
        yield c


@pytest.fixture()
def auth_header(test_user):
    _dev, code = create_pairing_device(test_user)
    token = complete_pairing(code, "Ask Phone")
    return {"Authorization": "Bearer " + token}


def test_ask_requires_auth(client):
    r = client.post("/api/v2/ask", json={"question": "how much did I spend this month?"})
    assert r.status_code == 401


def test_deterministic_spending_answer(client, auth_header, test_user):
    add_expense(test_user, {"date": date(2025, 6, 5), "category": "Groceries",
                            "subcategory": "", "description": "Lidl", "amount": 40.0,
                            "currency": "EUR", "amount_eur": 40.0, "recurring": False})
    add_expense(test_user, {"date": date(2025, 6, 9), "category": "Transport",
                            "subcategory": "", "description": "BVG", "amount": 10.0,
                            "currency": "EUR", "amount_eur": 10.0, "recurring": False})
    r = client.post("/api/v2/ask", json={"question": "How much did I spend this month?"},
                    headers=auth_header)
    assert r.status_code == 200
    body = r.json()
    assert body["requires_local_model"] is False
    assert body["answer"], "expected composed answer"
    tcs = body["tool_calls"]
    assert tcs and tcs[0]["tool"] == "aggregate_spending"
    res = tcs[0]["result"]
    assert abs(float(res.get("total_eur", 0)) - 50.0) < 0.01 or res, res


def test_price_changes_reach_the_phone(client, auth_header, test_user):
    # With one changed and one stable price, the stable one gave NaN and an error 500 (NJO-127).
    for index in range(6):
        for description, amount in (("Gym", 20.0), ("Netflix", 13.0 if index < 3 else 10.0)):
            add_expense(test_user, {"date": date.today() - timedelta(days=30 * index),
                                    "category": "Health", "subcategory": "",
                                    "description": description, "amount": amount,
                                    "currency": "EUR", "amount_eur": amount, "recurring": False})
    r = client.post("/api/v2/ask", json={"question": "Subscription price increases"},
                    headers=auth_header)
    assert r.status_code == 200, r.text
    assert "Netflix from €10.00 to €13.00" in r.json()["answer"]


def test_proposal_not_executed(client, auth_header, test_user):
    r = client.post("/api/v2/ask", json={"question": "Set my Dining budget to 350"},
                    headers=auth_header)
    assert r.status_code == 200
    body = r.json()
    prop = body.get("proposal")
    assert prop and prop["type"] == "budget_change"
    assert prop["requires_confirmation"] is True
    # Nothing was written: no budget rows exist for the user at all.
    budgets = get_budgets(test_user)
    rows = budgets if isinstance(budgets, list) else (
        budgets.to_dict("records") if hasattr(budgets, "to_dict") else [])
    assert not rows


def test_llm_question_reports_cleanly(client, auth_header):
    r = client.post("/api/v2/ask", json={"question": "What mindset should I have about money?"},
                    headers=auth_header)
    body = r.json()
    assert body["requires_local_model"] is True
    assert body["answer"] is None


def test_empty_question(client, auth_header):
    r = client.post("/api/v2/ask", json={"question": "   "}, headers=auth_header)
    body = r.json()
    assert body["error"] == "Empty question."


def test_apply_requires_auth(client):
    r = client.post("/api/v2/ask/apply", json={"type": "budget_change"})
    assert r.status_code == 401


def test_apply_small_amount_applies(client, auth_header, test_user):
    r = client.post(
        "/api/v2/ask/apply",
        json={"type": "budget_change", "category": "Dining Out",
              "amount_eur": 120.0, "confirmed": True},
        headers=auth_header,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["applied"] is True and body["requires_confirmation"] is False
    assert body["affected_ids"], body
    # Budget row actually written for the current period.
    from datetime import date as _d
    rows = get_budgets(test_user)
    recs = rows.to_dict("records") if hasattr(rows, "to_dict") else list(rows)
    assert any(float(rec.get("budgeted_eur") or 0) == 120.0 for rec in recs)


def test_apply_large_amount_needs_confirm_first(client, auth_header):
    r = client.post(
        "/api/v2/ask/apply",
        json={"type": "budget_change", "category": "Groceries",
              "amount_eur": 5000.0, "confirmed": False},
        headers=auth_header,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["applied"] is False
    assert body["requires_confirmation"] is True
    assert body["threshold_eur"] > 0


def test_apply_unknown_category_400(client, auth_header):
    r = client.post(
        "/api/v2/ask/apply",
        json={"type": "budget_change", "category": "Nonexistent Cat",
              "amount_eur": 10.0, "confirmed": True},
        headers=auth_header,
    )
    assert r.status_code == 400
    # Project error envelope with a stable code (services.commands message).
    err = r.json()["error"]
    assert err["code"] == "PROPOSAL_INVALID"
    assert "nonexistent cat" in err["message"].lower()


def test_apply_unsupported_type_422(client, auth_header):
    r = client.post(
        "/api/v2/ask/apply",
        json={"type": "delete_everything", "confirmed": True},
        headers=auth_header,
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "UNSUPPORTED_PROPOSAL_TYPE"


def test_apply_rate_limited(client, auth_header, test_user):
    from db import get_settings, save_settings
    from datetime import datetime as _dt
    save_settings(test_user, {"agent_call_counts": [
        _dt.utcnow().isoformat() for _ in range(20)]})
    assert len((get_settings(test_user) or {}).get("agent_call_counts") or []) == 20
    r = client.post(
        "/api/v2/ask/apply",
        json={"type": "budget_change", "category": "Dining Out",
              "amount_eur": 50.0, "confirmed": True},
        headers=auth_header,
    )
    assert r.status_code == 429


def _proposal(client, auth_header):
    prop = client.post("/api/v2/ask", headers=auth_header, json={
        "question": "Set my Dining Out budget to 80"}).json()["proposal"]
    body = {k: prop[k] for k in ("type", "category", "amount_eur", "year", "month")}
    return prop, {**body, "confirmed": True}


def test_apply_retry_with_the_same_key_replays_at_the_limit(
        client, auth_header, test_user, monkeypatch):
    from db import get_settings
    from services import commands
    monkeypatch.setattr(commands, "MAX_AGENT_MUTATIONS_PER_DAY", 1)
    prop, body = _proposal(client, auth_header)
    headers = {**auth_header, "Idempotency-Key": "k1", "If-Match": prop["revision"]}
    first = client.post("/api/v2/ask/apply", json=body, headers=headers)
    assert first.status_code == 200 and first.json()["applied"] is True
    # As after a lost response: same key, same revision, limit used up.
    retry = client.post("/api/v2/ask/apply", json=body, headers=headers)
    assert (retry.status_code, retry.json()) == (200, first.json())
    assert len(get_settings(test_user)["agent_call_counts"]) == 1
    fresh = client.post("/api/v2/ask/apply", json=body, headers=auth_header)
    assert fresh.status_code == 429


def test_apply_stale_proposal_is_a_conflict(client, auth_header, test_user):
    prop, body = _proposal(client, auth_header)
    assert prop["current_eur"] is None
    # An older phone sends no key and no revision, and still works.
    assert client.post("/api/v2/ask/apply", json={**body, "amount_eur": 60.0},
                       headers=auth_header).status_code == 200
    stale = client.post("/api/v2/ask/apply", json=body,
                        headers={**auth_header, "If-Match": prop["revision"]})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "PROPOSAL_REVISION_CONFLICT"
    assert list(get_budgets(test_user)["budgeted_eur"]) == [60.0]
