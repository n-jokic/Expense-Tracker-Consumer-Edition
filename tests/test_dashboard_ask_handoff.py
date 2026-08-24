"""Focused regressions for dashboard → Ask handoff and Streamlit theme config."""

from pathlib import Path
import sys
import os

import pytest
from streamlit.testing.v1 import AppTest

from auth import hash_password
from db import create_user, delete_user_account, init_db


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def handoff_user():
    init_db()
    uid = create_user("handoff_ui_user", "handoff_ui@example.com",
                      hash_password("test1234"), "UI Tester")
    yield uid
    delete_user_account(uid)


def test_dashboard_passes_full_scalar_pill_value():
    source = (ROOT / "app_pages" / "dashboard.py").read_text(encoding="utf-8")
    assert 'st.query_params["ask"] = _ask_pick' in source
    assert '_ask_pick[0]' not in source


class _SessionState(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def __setattr__(self, key, value):
        self[key] = value


@pytest.fixture()
def ask_module(monkeypatch):
    import streamlit as st

    session = _SessionState({
        "user_id": 1,
        "settings": {"ai_provider": "none"},
        "ask_history": [],
    })
    query_params = {}
    monkeypatch.setattr(st, "session_state", session)
    monkeypatch.setattr(st, "query_params", query_params)
    sys.modules.pop("app_pages.ask", None)
    import app_pages.ask
    return app_pages.ask, session, query_params


def test_dashboard_prompt_is_consumed_once_into_pending_and_history(ask_module):
    ask, session, query_params = ask_module
    query_params["ask"] = "How much did I spend this month?"

    assert ask._consume_dashboard_prompt() == "How much did I spend this month?"
    assert session["ask_pending"] == "How much did I spend this month?"
    assert session["ask_history"] == [{
        "role": "user",
        "content": "How much did I spend this month?",
    }]
    assert "ask" not in query_params

    assert ask._consume_dashboard_prompt() is None
    assert len(session["ask_history"]) == 1


def test_ask_app_consumes_dashboard_prompt_once(handoff_user):
    app_path = os.path.join(ROOT, "app.py")
    ask_path = os.path.join(ROOT, "app_pages", "ask.py")
    prompt = "How much did I spend this month?"
    at = AppTest.from_file(app_path, default_timeout=60)
    at.session_state["authenticated"] = True
    at.session_state["user_id"] = handoff_user
    at.session_state["username"] = "UI Tester"
    at.session_state["display_name"] = "UI Tester"
    at.session_state["household_id"] = None
    at.session_state["onboarding_complete"] = True
    at.session_state["onboarding_step"] = 0
    at.run()
    at.switch_page(ask_path)
    at.query_params = {"ask": prompt}
    at.run()
    assert not at.exception, at.exception
    assert [m["content"] for m in at.session_state["ask_history"]
            if m["role"] == "user"] == [prompt]

    at.run()
    assert [m["content"] for m in at.session_state["ask_history"]
            if m["role"] == "user"] == [prompt]


def test_theme_config_uses_only_streamlit_161_supported_scopes(caplog):
    import tomllib
    import streamlit.config as config

    with (ROOT / ".streamlit" / "config.toml").open("rb") as handle:
        parsed = tomllib.load(handle)

    theme = parsed["theme"]
    invalid_variant_keys = {
        "showSidebarBorder", "baseFontSize", "baseFontWeight",
        "chartCategoricalColors",
    }
    assert invalid_variant_keys <= theme.keys()
    for variant in ("light", "dark"):
        assert invalid_variant_keys.isdisjoint(theme[variant])
        assert theme[variant]["primaryColor"]
        assert theme[variant]["sidebar"]["backgroundColor"]

    with caplog.at_level("WARNING"):
        options = config.get_config_options(force_reparse=True)
    assert not any("not a valid config option" in rec.message for rec in caplog.records)
    assert options["theme.showSidebarBorder"].value is True
    assert options["theme.baseFontSize"].value == 15
    assert options["theme.baseFontWeight"].value == 400
    assert options["theme.chartCategoricalColors"].value
