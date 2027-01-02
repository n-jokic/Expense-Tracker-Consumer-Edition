"""
utils.py — compatibility shim (R6).

The canonical homes are now:
- domain.taxonomy  → CATEGORIES, CAT_LIST, ALL_SUBCATS, TAXONOMY_MIGRATION,
                     remap_category_subcategory, etc.
- domain.money     → SUPPORTED_CURRENCIES, DEFAULT_RATES, MAX_AMOUNT,
                     get_currency_symbol, get_rates, to_eur, to_display,
                     to_display_row, and related constants
- domain.periods   → filter_started_templates, compute_salary_cycle
- domain.validation/merchant → validation + merchant normalization
- ui.formatting    → fmt, fmt_row, fmt_dual
- here             → to_excel

This file re-exports from those modules so existing imports keep working
without a 30-file PR. New code should import from the canonical locations.
"""

# ── domain/taxonomy ────────────────────────────────────────────────────────
from domain.taxonomy import (
    CATEGORIES, INCOME_SOURCES, INCOME_TYPES, SAVINGS_GOALS,
    CAT_LIST, ALL_SUBCATS,
    TAXONOMY_MIGRATION, CATEGORY_RENAMES, _TAXONOMY_LOOKUP, _TRAVEL_SUBCATS,
    remap_category_subcategory, remap_fun_categories, remap_travel_categories,
)
# ── domain/money ───────────────────────────────────────────────────────────
from domain.money import (
    SUPPORTED_CURRENCIES, DEFAULT_RATES,
    NEAR_LIMIT_THRESHOLD, SAVINGS_TARGET_PCT, SAVINGS_GOAL_PCT,
    BACKUP_RETENTION_DAYS, MAX_AMOUNT, MAX_SAVINGS_TARGET,
    DEFAULT_FUN_CATEGORIES, DEFAULT_TRAVEL_CATEGORIES,
    find_rate, get_currency_symbol, get_rates, to_eur, to_display, to_display_row,
)
# ── domain/periods ─────────────────────────────────────────────────────────
from domain.periods import (
    filter_started_templates, compute_salary_cycle,
    month_bounds, parse_date,
)
# ── ui/formatting ──────────────────────────────────────────────────────────
from ui.formatting import _fmt_number, fmt, fmt_row, fmt_dual  # noqa: F401
import io as _io

# effective_category_budgets, the pools, the trip pacing and the export live
# here, not in domain/*. New code should NOT be added here.

def effective_category_budgets(m_bud) -> dict:
    if m_bud is None or m_bud.empty:
        return {}
    df = m_bud.copy()
    df["_sub"] = df["subcategory"].fillna("").astype(str).str.strip()
    eff = {}
    for cat, g in df.groupby("category"):
        subs = g[g["_sub"] != ""]
        if not subs.empty:
            eff[cat] = float(subs["budgeted_eur"].sum())
        else:
            eff[cat] = float(g["budgeted_eur"].sum())
    return eff

def fun_spent(expenses_df, categories, year: int, month: int) -> float:
    if expenses_df is None or expenses_df.empty or not categories:
        return 0.0
    m = expenses_df[(expenses_df["date"].dt.year == year) &
                    (expenses_df["date"].dt.month == month)]
    if m.empty:
        return 0.0
    # Not limited to the built-in names: users add and rename categories.
    pool = [str(c).strip() for c in categories if str(c or "").strip()]
    mask = m["category"].isin(pool)
    if "subcategory" in m.columns:
        mask = mask | m["subcategory"].isin(pool)
    return float(m[mask]["amount_eur"].sum())

def travel_spent(expenses_df, pairs, year: int) -> float:
    from services.travel_queries import travel_spending_year
    return travel_spending_year(expenses_df, pairs, year)


# ── #14 trip pacing primitives (mobile parity surface; extracted verbatim
# from the old travel page so desktop and phone share ONE implementation).
# tools/travel_fixtures.py pins these for the TS port.

def trip_days(t_start, t_end) -> int:
    """Inclusive trip length in days, minimum 1."""
    return max((t_end - t_start).days + 1, 1)


def trip_badge(t_start, t_end, today) -> str:
    """ongoing / upcoming / past relative to today."""
    if t_start <= today <= t_end:
        return "ongoing"
    return "upcoming" if t_start > today else "past"


def trip_elapsed_days(t_start, today, days) -> int:
    """Day-of-trip counter clamped to [0, days]."""
    return min(max((today - t_start).days + 1, 0), days)


def trip_per_day(envelope_eur: float, days: int) -> float:
    """Daily budget; zero envelope stays zero."""
    return envelope_eur / days if envelope_eur > 0 else 0.0


def trip_pace(is_active: bool, spent: float, per_day: float,
              elapsed: int, envelope_eur: float) -> str:
    """fast / on / none — only meaningful mid-trip."""
    if is_active and envelope_eur > 0 and spent > per_day * elapsed:
        return "fast"
    if is_active and envelope_eur > 0:
        return "on"
    return "none"


def travel_spent_in_range(expenses_df, pairs, start, end) -> float:
    """#14 windowed twin of travel_spent: sum over [start, end] inclusive."""
    from services.travel_queries import trip_spending
    return trip_spending(expenses_df, pairs, start, end)


from finance import classify_quadrant  # noqa: E402,F401  (moved)

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

_XL_UNSAFE_PREFIXES = ("=", "+", "@")

def _xl_safe(v):
    if isinstance(v, str):  # openpyxl refuses control characters
        v = ILLEGAL_CHARACTERS_RE.sub("", v)
    if isinstance(v, str) and v.startswith(_XL_UNSAFE_PREFIXES):
        return "'" + v
    if isinstance(v, str) and len(v) > 1 and v[0] == "-" and v[1].isdigit():
        return "'" + v
    return v

def to_excel(df) -> bytes:
    buf = _io.BytesIO()
    safe = df.copy()
    from pandas.api import types as pd_types
    for col in safe.columns:
        if pd_types.is_string_dtype(safe[col]) or safe[col].dtype == object:
            safe[col] = safe[col].astype(object).map(_xl_safe)
    safe.to_excel(buf, index=False, engine="openpyxl")
    return buf.getvalue()

def progress_ratio(value, target) -> float:
    """value/target clamped to [0.0, 1.0] for progress bars.

    Overdrawn/negative balances (intentionally unclamped in the ledger) must
    render as 0.
    Returns 0.0 when the target is missing or not positive.
    """
    try:
        v = float(value)
        t = float(target)
    except (TypeError, ValueError):
        return 0.0
    if t <= 0:
        return 0.0
    return min(max(v / t, 0.0), 1.0)
