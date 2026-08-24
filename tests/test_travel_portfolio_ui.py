"""Focused page-level checks for the Travel and Portfolio information hierarchy."""

import os
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from auth import hash_password
from db import (
    add_holding,
    bump_data_revision,
    create_user,
    delete_user_account,
    get_user_by_username,
    init_db,
    username_exists,
)


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP = os.path.join(ROOT, "app.py")
TRAVEL = os.path.join(ROOT, "app_pages", "travel.py")
PORTFOLIO = os.path.join(ROOT, "app_pages", "portfolio.py")
USERNAME = "travel_portfolio_ui_test"
EMAIL = "travel-portfolio-ui@example.com"


@pytest.fixture()
def ui_user():
    init_db()
    if username_exists(USERNAME):
        delete_user_account(get_user_by_username(USERNAME)["id"])
    uid = create_user(USERNAME, EMAIL, hash_password("test1234"), "Page Tester")
    bump_data_revision(uid, include_household=False)
    yield uid
    delete_user_account(uid)


def _page(uid, path):
    at = AppTest.from_file(APP, default_timeout=60)
    for key, value in {
        "authenticated": True,
        "user_id": uid,
        "username": USERNAME,
        "display_name": "Page Tester",
        "household_id": None,
        "onboarding_complete": True,
        "onboarding_step": 0,
    }.items():
        at.session_state[key] = value
    at.run()
    at.switch_page(path)
    at.run()
    assert not at.exception, at.exception
    return at


def test_travel_period_selector_is_main_content_and_settings_are_secondary(ui_user):
    at = _page(ui_user, TRAVEL)

    main_periods = [w for w in at.main.segmented_control
                    if w.label == "Travel period"]
    assert main_periods, "Travel period selector should be in the page content"
    assert not any(w.label == "Travel period" for w in at.sidebar.segmented_control)

    src = open(TRAVEL, encoding="utf-8").read()
    assert src.index('"Travel period"') < src.index(
        'st.expander("Travel budget settings"')
    assert any(getattr(x, "value", "") == "Current trips" for x in at.subheader)


def test_portfolio_exposes_import_tab_and_overview_actions(ui_user):
    add_holding(ui_user, {
        "symbol": "VWCE.DE", "name": "World ETF", "quantity": 2.0,
        "currency": "EUR", "cost_total": 200.0, "cost_eur": 200.0,
        "last_price": 120.0, "last_price_date": date.today(),
    })
    bump_data_revision(ui_user, include_household=False)
    at = _page(ui_user, PORTFOLIO)
    tabs = {tab.label for tab in at.tabs}
    assert {"Import broker CSV", "Record trade"} <= tabs
    labels = {button.label for button in at.button}
    assert {"Record buy", "Refresh prices"} <= labels


def test_portfolio_empty_state_keeps_import_trade_and_refresh_actions_visible(ui_user):
    at = _page(ui_user, PORTFOLIO)
    assert {tab.label for tab in at.tabs} >= {"Import broker CSV", "Record trade"}
    refresh = next(button for button in at.button if button.label == "Refresh prices")
    assert refresh.disabled is True


def test_portfolio_overview_has_kpis_when_holdings_exist(ui_user):
    add_holding(ui_user, {
        "symbol": "VWCE.DE", "name": "World ETF", "quantity": 2.0,
        "currency": "EUR", "cost_total": 200.0, "cost_eur": 200.0,
        "last_price": 120.0, "last_price_date": date.today(),
    })
    bump_data_revision(ui_user, include_household=False)
    at = _page(ui_user, PORTFOLIO)
    metrics = {metric.label for metric in at.metric}
    assert {"Market value", "Invested", "Gain / loss", "Holdings"} <= metrics
