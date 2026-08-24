"""Focused acceptance checks for the visible dashboard/AI repair."""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def test_forecast_readiness_rejects_gappy_observed_months():
    from forecasting import _ets_forecast

    # Mar–Aug is six consecutive months, but the earlier Jan→Aug range has a
    # missing February; ETS must keep its sparse-history fallback.
    dates = pd.to_datetime(["2026-01-10", "2026-03-10", "2026-04-10",
                            "2026-05-10", "2026-06-10", "2026-07-10",
                            "2026-08-10"])
    expenses = pd.DataFrame({"date": dates, "amount_eur": [1.0] * len(dates)})
    assert _ets_forecast(expenses) == (None, None, None)


def test_dashboard_period_selector_is_main_content_only():
    source = (ROOT / "app_pages" / "dashboard.py").read_text(encoding="utf-8")
    assert "with st.sidebar" not in source
    assert 'key="dash_period_kind"' in source
    assert 'key="dash_custom_start"' in source
    assert 'key="dash_custom_through"' in source


def test_dashboard_exposes_ai_panel_empty_state_and_local_intelligence():
    source = (ROOT / "app_pages" / "dashboard.py").read_text(encoding="utf-8")
    assert "Customize dashboard with AI" in source
    assert "No custom panels yet" in source
    assert "Local intelligence" in source
    assert "list_ml_models" in source
    assert "MIN_ROWS_FOR_ANOMALIES" in source
    assert "MIN_HISTORY_MONTHS" in source
    assert "configured but unavailable" in source
    assert "pd.period_range" in source
    assert "consecutive months with no gaps" in source
    for target in ("Forecast", "Insights", "Settings"):
        assert target in source


def test_ask_exposes_three_validated_panel_recipe_starters():
    source = (ROOT / "app_pages" / "ask.py").read_text(encoding="utf-8")
    assert "Build a dashboard panel" in source
    starters = (
        ("Show my spending trend chart", "__series__"),
        ("Show my category breakdown chart", "category_breakdown"),
        ("Show my top merchant breakdown chart", "merchant_breakdown"),
    )
    for starter, _route in starters:
        assert starter in source

    from ai.router import fast_route

    assert [fast_route(starter) for starter, _ in starters] == [
        route for _, route in starters
    ]
