"""
AppTest coverage for the Phase 3 UI work: grouped navigation, dashboard task
hub, persisted household invite code, and expense-history pagination.
"""

import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest
from streamlit.testing.v1 import AppTest

import llm
import queries as q
from db import (
    init_db, create_user, delete_user_account, username_exists,
    get_user_by_username, create_household, get_household_by_member,
    add_expense, add_income, add_loan, add_trip, bump_data_revision,
    save_settings, get_settings,
)
from auth import hash_password

APP_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app.py"))
APP_DIR = os.path.dirname(APP_PATH)

TEST_USERNAME = "ui_test_user"
TEST_EMAIL = "ui_test@example.com"


def _clear_cached_readers():
    """Keep AppTest fixtures isolated even though st.cache_data is process-wide."""
    for fn in (q._expenses, q._income, q._savings, q._savings_accounts,
               q._budgets, q._recurring,
               q._big_purchases, q._loans, q._loan_payments, q._holdings,
               q._holding_prices, q._audit, q._household_expenses,
               q._household_members):
        fn.clear()


@pytest.fixture()
def ui_user():
    init_db()
    _clear_cached_readers()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"), "UI Tester")
    bump_data_revision(uid, include_household=False)
    yield uid
    delete_user_account(uid)


def _authenticated(uid) -> AppTest:
    at = AppTest.from_file(APP_PATH, default_timeout=60)
    at.session_state["authenticated"] = True
    at.session_state["user_id"] = uid
    at.session_state["username"] = TEST_USERNAME
    at.session_state["display_name"] = "UI Tester"
    at.session_state["household_id"] = None
    at.session_state["onboarding_complete"] = True
    at.session_state["onboarding_step"] = 0
    at.run()
    assert not at.exception
    return at


def _text(elements) -> str:
    return " ".join(str(getattr(el, "value", "") or "") for el in elements)


def _by_type(elements, elem_type: str):
    return [el for el in elements if el.type == elem_type]


def _main_text(at: AppTest, elem_type: str) -> str:
    return " ".join(
        str(getattr(el, "value", "") or getattr(el, "label", "") or "")
        for el in at.main if el.type == elem_type)


def test_grouped_navigation_routes_every_group(ui_user):
    """The dict-based st.navigation must route pages from every group."""
    at = _authenticated(ui_user)
    for page in ("dashboard.py", "savings.py", "loans.py",
                 "forecast.py", "household.py"):
        at.switch_page(os.path.join(APP_DIR, "app_pages", page))
        at.run()
        assert not at.exception, f"group page {page} failed: {at.exception}"
        assert len(at.title) == 1, f"{page} rendered duplicate page H1s"


def test_loans_page_renders_with_current_month_payment(ui_user):
    """A normalized payment record must support the current-month overdue check."""
    today = date.today()
    loan_id = add_loan(ui_user, {
        "name": "UI test loan", "principal": 5000.0, "currency": "EUR",
        "principal_eur": 5000.0, "annual_rate": 5.0,
        "start_date": today - timedelta(days=100), "term_months": 24,
        "payment_day": today.day, "status": "active", "notes": "",
    })
    add_expense(ui_user, {
        "date": today, "category": "Loans & Debt",
        "subcategory": "Loan Repayment", "description": "Current payment",
        "amount": 215.0, "currency": "EUR", "amount_eur": 215.0,
        "recurring": False, "loan_id": loan_id, "notes": "",
    })
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "loans.py"))
    at.run()
    assert not at.exception, f"loans page failed with payment: {at.exception}"


def test_travel_page_renders_trip_with_spending(ui_user):
    """A stored trip's Python dates must render without a second .date()."""
    today = date.today()
    trip_id = add_trip(ui_user, {
        "name": "UI test trip", "destination": "Lisbon",
        "start_date": today - timedelta(days=1),
        "end_date": today + timedelta(days=5),
        "envelope_eur": 500.0, "dest_currency": "EUR",
        "participants_json": [],
    })
    add_expense(ui_user, {
        "date": today, "category": "Travel", "subcategory": "",
        "description": "Trip lunch", "amount": 25.0,
        "currency": "EUR", "amount_eur": 25.0,
        "recurring": False, "notes": "",
    })
    bump_data_revision(ui_user, include_household=False)
    _clear_cached_readers()
    at = _authenticated(ui_user)
    # Regression: the old implementation reused this button key for the
    # coordinate tuple and later attempted True[0].
    at.session_state[f"trip_geo_{trip_id}"] = True
    at.switch_page(os.path.join(APP_DIR, "app_pages", "travel.py"))
    at.run()
    assert not at.exception, f"travel page failed with trip: {at.exception}"
    assert "UI test trip" in _main_text(at, "markdown")


def test_income_page_renders_active_salary_with_live_income_schema(ui_user):
    today = date.today()
    save_settings(ui_user, {
        "salary_active": True, "salary_amount": 3000.0,
        "salary_currency": "EUR", "salary_day": 1,
    })
    add_income(ui_user, {
        "date": today, "source": "Fixed salary",
        "income_type": "Salary", "hours": None, "rate": None,
        "budgeted": 3000.0, "actual": 3000.0,
        "currency": "EUR", "budgeted_eur": 3000.0,
        "actual_eur": 3000.0, "notes": "",
    })
    bump_data_revision(ui_user, include_household=False)
    _clear_cached_readers()
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "log_income.py"))
    at.run()
    assert not at.exception, f"salary page failed with live income row: {at.exception}"
    text = _main_text(at, "markdown") + " " + _main_text(at, "caption")
    assert "My fixed salary" in text or "Salary" in text


@pytest.mark.parametrize("currency, actual, salary", [
    ("USD", 1100.0, (1000.0, "EUR")),    # 880 EUR: no raise
    ("USD", 1500.0, (1500.0, "USD")),    # 1200 EUR: a raise
    ("EUR", 1000.0, (1000.0, "EUR")),
    ("EUR", 1001.0, (1001.0, "EUR")),
])
def test_logged_salary_is_a_raise_only_when_it_is_worth_more(
        ui_user, currency, actual, salary):
    """NJO-32: 1100 USD is not a raise over 1000 EUR."""
    save_settings(ui_user, {
        "salary_active": True, "salary_amount": 1000.0, "salary_currency": "EUR",
        "currency_rates": {"USD": 1.25},
        # The page would otherwise fetch live rates and replace this one.
        "rates_updated_at": datetime.now(timezone.utc)})
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "log_income.py"))
    at.run()
    next(w for w in at.selectbox if w.key == "inc_type").select("Salary").run()
    next(w for w in at.selectbox if w.key == "inc_cur").select(currency).run()
    next(w for w in at.checkbox if w.label.startswith("Use my fixed")).uncheck().run()
    next(w for w in at.number_input if w.label.startswith("Actual")).set_value(actual)
    _widget(at.button, "Save income").click().run()
    assert not at.exception
    saved = get_settings(ui_user)
    assert (saved["salary_amount"], saved["salary_currency"]) == salary


def test_dashboard_task_hub_quick_actions(ui_user):
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "dashboard.py"))
    at.run()
    assert not at.exception
    assert len(at.title) == 1, "routed page should have one shared H1"
    assert "Dashboard" in str(at.title[0].value)
    assert any("selected period" in str(c.value).lower() or
               "headline balances" in str(c.value).lower()
               for c in at.caption)
    main_text = _main_text(at, "markdown") + " " + _main_text(at, "caption")
    assert "Quick actions" in main_text


@pytest.mark.parametrize("with_expense", [False, True])
def test_household_dashboard_without_a_category(ui_user, with_expense):
    """NJO-53: the top category is a dash when no expense has a category."""
    create_household(ui_user, "UI Test Home")
    if with_expense:
        add_expense(ui_user, {"date": date.today(), "category": None,
                              "description": "x", "amount": 40.0,
                              "currency": "EUR", "amount_eur": 40.0})
    _clear_cached_readers()
    at = _authenticated(ui_user)
    at.session_state["dash_view"] = "Household"
    at.switch_page(os.path.join(APP_DIR, "app_pages", "dashboard.py"))
    at.run()
    assert not at.exception, at.exception
    assert _widget(at.metric, "Top category").value == "—"


def test_household_invite_code_persists(ui_user):
    hh = get_household_by_member(ui_user)
    if not hh:
        create_household(ui_user, "UI Test Home")
        hh = get_household_by_member(ui_user)
    code = hh["invite_code"]
    at = _authenticated(ui_user)
    at.session_state["household_id"] = hh["id"]
    at.switch_page(os.path.join(APP_DIR, "app_pages", "household.py"))
    at.run()
    assert not at.exception
    code_values = [str(el.value) for el in at.main if el.type == "code"]
    assert any(code in v for v in code_values), \
        f"invite code {code} not displayed on household page"
    assert "Share this code" in _main_text(at, "caption")


def test_expense_history_pagination_controls(ui_user):
    for i in range(60):
        add_expense(ui_user, {
            "date": date(2025, 6, 1) + timedelta(days=i % 28),
            "category": "Other", "subcategory": "Miscellaneous",
            "description": f"ui expense {i}", "amount": 1.0,
            "currency": "EUR", "amount_eur": 1.0,
            "recurring": False, "notes": "",
        })
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "log_expense.py"))
    at.run()
    assert not at.exception
    assert "Showing" in _main_text(at, "caption"), "pagination indicator missing"
    labels = [el.label for el in at.main if el.type == "selectbox"]
    assert any("Rows per page" in (lbl or "") for lbl in labels), \
        "page-size selector missing"


def test_dashboard_with_start_month_template_no_crash(ui_user):
    """Regression: a recurring template with a start_month used to shadow the
    page-level `sm` month-filter variable with a string and crash the
    dashboard with TypeError ('>' not supported between 'str' and 'int')."""
    from db import add_recurring
    add_recurring(ui_user, {
        "category": "Entertainment", "subcategory": "Streaming Services",
        "description": "Netflix", "amount": 12.99, "currency": "EUR",
        "amount_eur": 12.99, "due_day": 5, "start_month": "2025-01",
        "notes": "", "active": True,
    })
    add_expense(ui_user, {
        "date": date(2025, 6, 1), "category": "Other",
        "subcategory": "Miscellaneous", "description": "anything",
        "amount": 1.0, "currency": "EUR", "amount_eur": 1.0,
        "recurring": False, "notes": "",
    })
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "dashboard.py"))
    at.run()
    assert not at.exception, f"dashboard crashed: {at.exception}"
    labels = [str(getattr(el, "label", "") or "") for el in at.main]
    assert any("Fixed costs" in lbl for lbl in labels), \
        "fixed-costs metric missing from dashboard"


def test_savings_page_asks_before_a_negative_balance(ui_user):
    from db import get_savings
    from services.commands import deposit_to_goal, withdraw_from_goal
    add_income(ui_user, {"date": date.today(), "source": "S",
                         "income_type": "Salary", "budgeted": 100.0,
                         "budgeted_eur": 100.0, "actual": 100.0,
                         "actual_eur": 100.0, "currency": "EUR", "notes": ""})
    deposit_to_goal(ui_user, "Trip", 100.0,
                    entry_date=date.today() - timedelta(days=5))
    withdraw_from_goal(ui_user, "Trip", 80.0)
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "savings.py"))
    at.run()
    at.button(key="sav_del_btn").click().run()
    assert not at.exception, at.exception
    assert "the balance of Trip would be -80.00 €" in _text(at.warning)
    assert len(get_savings(ui_user)) == 2
    at.button(key="sav_confirm_no").click().run()
    assert "would be -80.00" not in _text(at.warning)
    at.button(key="sav_del_btn").click().run()
    at.button(key="sav_confirm_yes").click().run()
    assert not at.exception, at.exception
    assert get_savings(ui_user)["deposited_eur"].tolist() == [-80.0]


def test_savings_page_goal_cards_and_term_deposits(ui_user):
    """The new savings page must render goal cards (with quick-action buttons)
    and term-deposit account cards when the user has data."""
    from db import add_savings, add_savings_account
    add_savings(ui_user, {
        "date": date(2025, 1, 1), "goal_name": "Laptop", "target_eur": 1500.0,
        "deposited": 300.0, "currency": "EUR", "deposited_eur": 300.0,
        "interest_rate": 3.0, "balance_eur": 300.0, "notes": "",
    })
    add_savings(ui_user, {
        "date": date(2025, 2, 1), "goal_name": "Laptop", "target_eur": 1500.0,
        "deposited": 200.0, "currency": "EUR", "deposited_eur": 200.0,
        "interest_rate": 3.0, "balance_eur": 500.0, "notes": "",
    })
    add_savings_account(ui_user, {
        "goal_name": "Laptop", "name": "6-month CD", "amount": 500.0,
        "currency": "EUR", "amount_eur": 500.0, "annual_rate": 4.0,
        "start_date": date.today(), "maturity_date": date.today() + timedelta(days=180),
        "status": "active", "notes": "",
    })
    bump_data_revision(ui_user, include_household=False)
    _clear_cached_readers()
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "savings.py"))
    at.run()
    assert not at.exception, f"savings page crashed: {at.exception}"
    text = (_main_text(at, "markdown") + " " + _main_text(at, "caption")
            + " " + _main_text(at, "subheader"))
    assert "Term-deposit accounts" in text
    assert "6-month CD" in text
    btn_labels2 = [str(getattr(el, "label", "") or "") for el in at.main
                   if el.type == "button"]
    assert any("Deposit" == lbl for lbl in btn_labels2)
    assert any("Withdraw" == lbl for lbl in btn_labels2)
    assert any("Edit goal" == lbl for lbl in btn_labels2)


# ── AI assistant UI ───────────────────────────────────────────────────────────

def _broken_llama_cpp():
    """Simulate a machine without the llama.cpp runtime: importing the module
    raises OSError (the DLL-load failure mode) — the page must degrade to an
    error banner, never crash."""
    class _Broken:
        def __getattr__(self, name):
            raise OSError("DLL load failed")
    return _Broken()


def test_ask_page_error_does_not_pollute_history(ui_user, tmp_path, monkeypatch):
    """Regression (B1.1): a failed provider call must surface as an st.error
    banner — NOT be appended to ask_history as an assistant message (which
    would later be fed back into prompts as 'CHAT SO FAR' context)."""
    model_path = tmp_path / "model.gguf"
    model_path.write_bytes(b"GGUF")
    save_settings(ui_user, {"ai_provider": "local",
                            "ai_local_model": str(model_path)})
    monkeypatch.setitem(sys.modules, "llama_cpp", _broken_llama_cpp())
    llm._local_cache = ()
    llm._last_result = None

    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "ask.py"))
    at.run()
    assert not at.exception, at.exception
    assert at.chat_input, "chat input missing from ask page"

    at.chat_input[0].set_value("Give me a detailed financial narrative.")
    at.run()
    assert not at.exception, at.exception

    # A real error banner with the pointer must appear.
    err_text = " ".join(str(getattr(el, "value", "") or "") for el in at.error)
    assert err_text, "expected an error banner for the failed generation"
    assert "Settings" in err_text

    # And the failed turn was NOT stored: history has only the user's turn.
    hist = at.session_state["ask_history"]
    assert len(hist) == 1, f"failed turn polluted history: {hist}"
    assert hist[0]["role"] == "user"


def test_ask_page_pills_show_on_empty_chat(ui_user):
    """The suggestion pills render only while the chat is empty (B1.2)."""
    from crypto import encrypt_str
    save_settings(ui_user, {"ai_provider": "api",
                            "ai_api_key_enc": encrypt_str("sk-test")})
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "ask.py"))
    at.run()
    assert not at.exception, at.exception
    # One chat input, and the pills widget exists on the empty chat.
    assert at.chat_input
    assert any(el.type == "button_group" for el in at.main), \
        "suggestion pills missing on empty chat"
    assert not at.session_state["ask_history"]


def _save_ml_version(uid):
    from datetime import datetime
    from db import save_ml_model
    from ml.registry import ModelInfo

    return save_ml_model(uid, ModelInfo(
        "categorizer", 1, 42, datetime(2026, 1, 1), "fp", {"accuracy": 0.9}))


@pytest.mark.parametrize("label", [
    "Deactivate", "Activate", "Discard", "Activate selected", "Discard selected"])
def test_stale_ml_click_does_not_change_the_models(ui_user, label):
    """NJO-23: another session changes the models while this tab is open."""
    from db import activate_ml_model, get_active_ml_model, list_ml_models

    v1, v2 = _save_ml_version(ui_user), _save_ml_version(ui_user)
    if label == "Deactivate":
        activate_ml_model(ui_user, "categorizer", v1.version)
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "settings.py"))
    at.run()
    assert not at.exception
    button = next(b for b in at.button if b.label == label)

    # The tab still shows the state above when the other session acts.
    if label == "Deactivate":
        activate_ml_model(ui_user, "categorizer", v2.version)
    elif label in ("Activate", "Discard"):
        _save_ml_version(ui_user)
    else:
        activate_ml_model(ui_user, "categorizer", v2.version)
    active = get_active_ml_model(ui_user, "categorizer")
    versions = [m.version for m in list_ml_models(ui_user)]

    button.click().run()
    assert not at.exception
    assert get_active_ml_model(ui_user, "categorizer") == active
    assert [m.version for m in list_ml_models(ui_user)] == versions


def test_category_edits_keep_the_order_of_the_list(ui_user):
    """NJO-37: an edit that changes nothing leaves the list as it was, and a
    new category is the last one, also after a deletion."""
    from db import (effective_taxonomy, ensure_user_taxonomy_seeded,
                    soft_delete_user_category, upsert_user_category)

    ensure_user_taxonomy_seeded(ui_user)
    upsert_user_category(ui_user, "Plain", [], 5000)
    soft_delete_user_category(ui_user, "Transport")
    before = effective_taxonomy(ui_user)
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "settings.py"))
    at.run()
    for category in ("Groceries", "Plain"):
        at.button(key=f"cat_ren_{category}").click().run()
        _widget(at.button, "Save changes").click().run()
        assert not at.exception
        assert effective_taxonomy(ui_user) == before

    _widget(at.text_input, "New category name").set_value("Newest")
    _widget(at.button, "Add category").click().run()
    assert not at.exception
    assert effective_taxonomy(ui_user)[0] == [*before[0], "Newest"]


def test_settings_page_deletes_the_account_only_with_the_password(ui_user):
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "settings.py"))
    at.run()
    _widget(at.text_input, "Type DELETE to confirm").set_value("DELETE")
    _widget(at.text_input, "Your password").set_value("wrong")
    _widget(at.button, "Delete account permanently").click().run()
    assert username_exists(TEST_USERNAME)
    _widget(at.text_input, "Your password").set_value("test1234")
    _widget(at.button, "Delete account permanently").click().run()
    assert not username_exists(TEST_USERNAME)


def test_settings_page_renders_ai_section(ui_user):
    """The AI assistant settings moved to app_pages/settings_ai.py must still
    render inside the Settings → Notifications tab (C2)."""
    at = _authenticated(ui_user)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "settings.py"))
    at.run()
    assert not at.exception, at.exception
    text = (_main_text(at, "markdown") + " " + _main_text(at, "caption")
            + " " + _main_text(at, "subheader"))
    assert "AI assistant (optional)" in text


def _ai_settings_page(uid):
    at = _authenticated(uid)
    at.switch_page(os.path.join(APP_DIR, "app_pages", "settings.py"))
    at.run()
    assert not at.exception, at.exception
    return at


def _widget(widgets, label):
    return next(w for w in widgets if w.label == label)


def test_api_family_shows_its_own_address_and_model(ui_user):
    """NJO-29: the family change replaces defaults, never typed values."""
    save_settings(ui_user, {"ai_provider": "api"})
    at = _ai_settings_page(ui_user)
    assert _widget(at.text_input, "API base URL").value == "https://openrouter.ai/api/v1"

    _widget(at.selectbox, "API family").select("anthropic").run()
    assert _widget(at.text_input, "API base URL").value == "https://api.anthropic.com"
    assert _widget(at.text_input, "Model name").value == "claude-haiku-5-5"

    _widget(at.text_input, "Model name").input("my-model").run()
    _widget(at.selectbox, "API family").select("gemini").run()
    assert (_widget(at.text_input, "API base URL").value
            == "https://generativelanguage.googleapis.com/v1beta")
    assert _widget(at.text_input, "Model name").value == "my-model"

    _widget(at.button, "Save AI settings").click().run()
    assert not at.exception
    saved = get_settings(ui_user)
    assert saved["ai_api_kind"] == "gemini"
    assert saved["ai_api_base"] == "https://generativelanguage.googleapis.com/v1beta"
    assert saved["ai_api_model"] == "my-model"


@pytest.mark.parametrize("button", ["Save AI settings", "Test summary"])
def test_api_family_change_needs_a_new_key(ui_user, button, monkeypatch):
    """NJO-29: the stored key must not go to the provider of another family."""
    import requests
    from crypto import encrypt_str

    calls = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: calls.append(a))
    save_settings(ui_user, {"ai_provider": "api",
                            "ai_api_key_enc": encrypt_str("test-key")})
    at = _ai_settings_page(ui_user)
    _widget(at.selectbox, "API family").select("anthropic").run()
    _widget(at.button, button).click().run()
    assert not at.exception
    assert any("API key" in e.value for e in at.error)
    assert calls == []
    assert get_settings(ui_user)["ai_api_kind"] is None
