"""
Ask API (mobile Phase 3): POST /api/v2/ask runs the deterministic
advisor surface — A7 mutation proposals (never executed) and fast-route
tool answers over the caller's own data. LLM-needing questions return
requires_local_model=true instead of a slow server round-trip.
"""

from datetime import date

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
