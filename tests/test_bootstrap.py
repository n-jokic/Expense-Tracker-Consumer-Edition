"""
Bootstrap endpoint tests (Sync v3, mobile Phase 2): GET /api/v2/bootstrap
returns settings, canonical rates, effective taxonomy, and data revision
behind token auth.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import api
import db
from db import (
    init_db, create_user, delete_user_account, username_exists,
    get_user_by_username, create_pairing_device, complete_pairing,
)
from auth import hash_password
from domain.taxonomy import CATEGORIES

TEST_USERNAME = "bootstrap_test_user"
TEST_EMAIL = "bootstrap_test@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"), "Boot")
    yield uid
    delete_user_account(uid)


@pytest.fixture()
def client():
    api._pair_attempts.clear()
    with TestClient(api.app) as c:
        yield c
    api._pair_attempts.clear()


@pytest.fixture()
def auth_token(test_user):
    dev_id, code = create_pairing_device(test_user)
    return complete_pairing(code, "Boot Phone")


def test_bootstrap_requires_token(client):
    assert client.get('/api/v2/bootstrap').status_code == 401
    assert client.get('/api/v2/bootstrap',
                      headers={"Authorization": "Bearer nope"}).status_code == 401


def test_bootstrap_shape_and_values(client, auth_token, test_user):
    r = client.get('/api/v2/bootstrap',
                   headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 200
    body = r.json()
    assert body['user_id'] == test_user
    assert isinstance(body['revision'], int)
    assert isinstance(body['server_time'], str)
    # Canonical rates: EUR forced to 1.0 (same engine as desktop math).
    assert body['rates']['EUR'] == 1.0
    # Effective taxonomy: all defaults present plus the reserved
    # 'Uncategorized' marker the live registry seeds last.
    eff = body['taxonomy']['categories']
    assert set(CATEGORIES).issubset(set(eff))
    assert 'Uncategorized' in eff
    assert isinstance(body['taxonomy']['subcategories'], dict)
    # Settings carry the documented knobs.
    assert "fun_money" in body["settings"]
    assert "monthly_budget" in body["settings"]


def test_bootstrap_carries_the_display_currency_and_the_day_of_its_rate(client, auth_token, test_user):
    headers = {"Authorization": f"Bearer {auth_token}"}
    settings = client.get('/api/v2/bootstrap', headers=headers).json()["settings"]
    assert settings["rates_updated_at"] is None  # never updated from the internet
    db.save_settings(test_user, {"default_currency": "RSD", "currency_rates": {"RSD": 117.2},
                                 "rates_updated_at": datetime(2026, 6, 1, 8, 30)})
    body = client.get('/api/v2/bootstrap', headers=headers).json()
    assert body["settings"]["default_currency"] == "RSD"
    assert body["settings"]["rates_updated_at"].startswith("2026-06-01")
    assert body["rates"]["RSD"] == 117.2


def test_bootstrap_carries_the_category_budgets(client, auth_token, test_user):
    db.add_budget(test_user, {"year": 2026, "month": 6, "category": "Groceries",
                              "subcategory": "Fresh", "budgeted_eur": 250.5})
    with db.get_session() as s:  # an old row with empty columns
        s.add(db.Budget(user_id=test_user, year=2026, month=7, category="Transport",
                        subcategory=None, budgeted_eur=None))
        s.add(db.Budget(user_id=test_user, category="Dining", budgeted_eur=5.0))
        s.commit()
    r = client.get('/api/v2/bootstrap',
                   headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 200
    assert r.json()["budgets"] == [
        {"year": 2026, "month": 6, "category": "Groceries", "subcategory": "Fresh",
         "budgeted_eur": 250.5},
        {"year": 2026, "month": 7, "category": "Transport", "subcategory": "",
         "budgeted_eur": 0.0}]
