"""Focused acceptance checks for the visible dashboard/AI repair."""

import pandas as pd

def test_forecast_readiness_rejects_gappy_observed_months():
    from forecasting import _ets_forecast

    # Mar–Aug is six consecutive months, but the earlier Jan→Aug range has a
    # missing February; ETS must keep its sparse-history fallback.
    dates = pd.to_datetime(["2026-01-10", "2026-03-10", "2026-04-10",
                            "2026-05-10", "2026-06-10", "2026-07-10",
                            "2026-08-10"])
    expenses = pd.DataFrame({"date": dates, "amount_eur": [1.0] * len(dates)})
    assert _ets_forecast(expenses) == (None, None, None)


def test_the_panel_starters_need_no_ai():
    from ai.router import fast_route

    starters = {
        "Show my spending trend chart": "__series__",
        "Show my category breakdown chart": "category_breakdown",
        "Show my top merchant breakdown chart": "merchant_breakdown",
    }
    assert {text: fast_route(text) for text in starters} == starters
