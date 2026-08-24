"""#27 — UI consistency kit: canonical KPI band adoption, palette
discipline (no raw hex outside ui/styles.py, charts on CHART_COLORS)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _src(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_page_kpi_band_helper_exists_and_is_canonical():
    src = _src("ui", "panel.py")
    assert "def page_kpi_band(metrics" in src
    assert "border=True" in src          # bordered cards are part of the kit


def test_migrated_pages_use_the_kpi_band_helper():
    for page in ("loans.py", "travel.py", "savings.py"):
        assert "page_kpi_band([" in _src("app_pages", page), page


def test_all_navigation_pages_use_the_shared_dashboard_shell():
    pages = {
        "dashboard.py": ("app_pages",),
        "log_expense.py": ("app_pages",),
        "log_income.py": ("app_pages",),
        "savings.py": ("app_pages",),
        "bank_import_view.py": ("app_pages", "bank_import.py"),
        "budgets.py": ("app_pages",),
        "recurring.py": ("app_pages",),
        "loans.py": ("app_pages",),
        "big_purchases.py": ("app_pages",),
        "travel.py": ("app_pages",),
        "portfolio.py": ("app_pages",),
        "forecast.py": ("app_pages",),
        "insights_view.py": ("app_pages", "insights.py"),
        "ask.py": ("app_pages",),
        "rewards.py": ("app_pages",),
        "household.py": ("app_pages",),
        "audit_log.py": ("app_pages",),
        "settings.py": ("app_pages",),
    }
    markers = ("PanelSpec", "page_kpi_band", "help_expander", "grouped_board")
    for page, locations in pages.items():
        sources = [_src(*locations, page)] if len(locations) == 1 else [
            _src(locations[0], page), _src(locations[1])]
        combined = "\n".join(sources)
        assert any(marker in combined for marker in markers), page
        if page != "dashboard.py":
            # Page identity is rendered once by app.py so routed pages do not
            # create duplicate H1s. Keep the page's explanatory content and
            # help affordance local to the page.
            assert "render_page_header(" in _src("app.py"), page
            assert "st.caption(" in combined, page
            assert "help_expander(" in combined, page


def test_primary_sections_use_shared_panels():
    expected = {
        "log_income.py": ("income_fixed_salary", "income_add_template"),
        "travel.py": (),
        "recurring.py": ("recurring_add_template",),
        "portfolio.py": ("portfolio_manage_holdings",),
        "savings.py": ("savings_manage_entries",),
    }
    for page, markers in expected.items():
        src = _src("app_pages", page)
        if page != "travel.py":
            assert "from ui.panel import" in src, page
            assert "panel(" in src, page
        for marker in markers:
            assert marker in src, f"{page}: missing {marker}"


def test_ui_owned_decorative_emojis_are_not_rendered():
    # Badge and milestone icons are data-driven and intentionally remain in
    # rewards.py. These are UI-owned status/decorative glyphs only.
    disallowed = re.compile("[✅⏳🟢📁✏️☕🍔🚌⚠️🎯⭐🐷🏦🖥️🛒↩️🗑️😕✈️🧪📱🔒➕]")
    offenders = []
    for py in ROOT.joinpath("app_pages").glob("*.py"):
        if py.name == "rewards.py":
            continue
        for i, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            if disallowed.search(line):
                offenders.append(f"{py.name}:{i}")
    assert offenders == []


HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")


def test_no_raw_hex_outside_ui_styles():
    offenders = []
    for directory in ("app_pages", "ui"):
        for py in ROOT.joinpath(directory).glob("*.py"):
            if py.name == "styles.py":
                continue
            for i, line in enumerate(
                    py.read_text(encoding="utf-8").splitlines(), 1):
                if HEX_RE.search(line):
                    offenders.append(f"{py.name}:{i}")
    assert offenders == []


def test_inline_charts_use_the_palette():
    # every plotly express call in app_pages sits within 4 lines of a
    # palette reference (CHART_COLORS / C_* constants).
    bad = []
    for py in ROOT.joinpath("app_pages").glob("*.py"):
        lines = py.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if re.search(r"px\.(bar|line|pie|area)\(", line):
                window = "\n".join(lines[i:i + 5])
                if not re.search(r"CHART_COLORS|C_[A-Z]+", window):
                    bad.append(f"{py.name}:{i + 1}")
    assert bad == []
