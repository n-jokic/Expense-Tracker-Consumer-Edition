"""Contracts for the desktop shell and dashboard visual hierarchy."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _read(*parts: str) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_app_renders_one_shared_page_identity_before_page_body():
    src = _read("app.py")
    assert "render_page_header(" in src
    assert "pg.run()" in src
    assert src.index("render_page_header(") < src.index("pg.run()")


def test_dashboard_period_and_kpis_are_reserved_before_detail_panels():
    src = _read("app_pages", "dashboard.py")
    assert "kpi_slot = st.container()" in src
    assert src.index('key="dash_period_kind"') < src.index('title="Quick actions"')
    assert src.index("kpi_slot") < src.index('title="Where your money goes"')


def test_theme_declares_financial_surface_tokens():
    src = _read(".streamlit", "config.toml")
    for token in (
        "borderColor",
        "baseRadius",
        "headingFontSizes",
        "showSidebarBorder",
        "chartCategoricalColors",
        "dataframeHeaderBackgroundColor",
    ):
        assert token in src


def test_sidebar_identity_and_secondary_groups_are_explicit():
    src = _read("app.py")
    assert "Expense Tracker" in src
    assert 'st.expander("Exchange rates"' in src
    assert 'st.expander("Phone access"' in src
    assert 'st.expander("Rewards"' in src


def test_household_route_has_specific_shared_header_description():
    shell = _read("ui", "shell.py")
    assert '"Household": "Share a focused view' in shell
