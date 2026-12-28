"""
domain/periods.py — canonical period helpers (Streamlit-free).

Covers month_bounds / parse_date / compute_salary_cycle /
filter_started_templates and related period utilities. utils.py will shim
from here after R6.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta as _td

import pandas as pd


@dataclass(frozen=True)
class Period:
    """A non-empty date range with a single, half-open boundary contract."""

    start: _date
    end_exclusive: _date

    def __post_init__(self) -> None:
        if self.end_exclusive <= self.start:
            raise ValueError("period end_exclusive must be after start")

    def contains(self, value: _date) -> bool:
        return self.start <= value < self.end_exclusive


def custom_period(start: _date, end_exclusive: _date) -> Period:
    return Period(start, end_exclusive)


def year_period(year: int) -> Period:
    return Period(_date(year, 1, 1), _date(year + 1, 1, 1))


def quarter_period(year: int, quarter: int) -> Period:
    if quarter not in (1, 2, 3, 4):
        raise ValueError("quarter must be 1, 2, 3, or 4")
    first_month = 1 + (quarter - 1) * 3
    end_year, end_month = (year + 1, 1) if quarter == 4 else (year, first_month + 3)
    return Period(_date(year, first_month, 1), _date(end_year, end_month, 1))


def month_period(month: str) -> Period:
    """'current', 'last', or 'YYYY-MM' as a half-open period."""
    m = (month or "current").strip().lower()
    today = _date.today()
    if m in ("current", "this", "now"):
        first = today.replace(day=1)
    elif m in ("last", "previous"):
        first = (today.replace(day=1) - _td(days=1)).replace(day=1)
    else:
        try:
            first = datetime.strptime(m, "%Y-%m").date().replace(day=1)
        except ValueError:
            raise ValueError("month must be 'current', 'last', or 'YYYY-MM'")
    return Period(first, (first.replace(day=28) + _td(days=4)).replace(day=1))


def month_weights(period: Period) -> list[tuple[int, int, float]]:
    """Calendar months touched by a period and the covered fraction of each."""
    cursor = period.start.replace(day=1)
    result = []
    while cursor < period.end_exclusive:
        end = (cursor.replace(day=28) + _td(days=4)).replace(day=1)
        overlap_start = max(cursor, period.start)
        overlap_end = min(end, period.end_exclusive)
        if overlap_start < overlap_end:
            result.append((cursor.year, cursor.month,
                           (overlap_end - overlap_start).days / (end - cursor).days))
        cursor = end
    return result


def month_bounds(month: str) -> tuple[_date, _date]:
    """'current', 'last', or 'YYYY-MM' → (first_day, first_day_of_next)."""
    period = month_period(month)
    return period.start, period.end_exclusive


def parse_date(d: str | None) -> _date:
    if not d:
        return _date.today()
    d = d.strip().lower()
    if d in ("today", "now"):
        return _date.today()
    if d == "yesterday":
        return _date.today() - _td(days=1)
    try:
        return datetime.strptime(d, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("date must be 'YYYY-MM-DD', 'today', or 'yesterday'")


def due_date_for(due_day: int, year: int, month: int) -> _date:
    """Clamp a template's due day into the month (31 -> Feb 28/29 etc.)."""
    last = calendar.monthrange(year, month)[1]
    return _date(year, month, min(int(due_day), last))


def filter_started_templates(df, year: int, month: int):
    """Recurring templates whose start_month ("YYYY-MM") is on or before the
    given month. None/blank start_month = always active (legacy templates),
    and frames without the column pass through unchanged."""
    if df is None or df.empty or "start_month" not in df.columns:
        return df
    cur = f"{year:04d}-{month:02d}"
    started = df["start_month"].fillna("").astype(str).str.strip()
    return df[(started == "") | (started <= cur)]


def unlogged_templates(recurring_df: pd.DataFrame, expenses_df: pd.DataFrame,
                       today: _date) -> list:
    """Active templates with no expense logged this month.

    Matching: expense.rec_template_id == template id (new rows), with a
    description+amount fallback for rows logged before template links existed.
    Templates whose start_month hasn't arrived yet are never "unlogged".
    """
    active = recurring_df[recurring_df["active"] == True]
    if active.empty:
        return []
    active = filter_started_templates(active, today.year, today.month)
    if active.empty:
        return []

    template_ids = set()
    desc_amounts = set()
    if not expenses_df.empty:
        m_exp = expenses_df[(expenses_df["date"].dt.year == today.year) &
                             (expenses_df["date"].dt.month == today.month)]
        if "rec_template_id" in m_exp.columns:
            template_ids = set(m_exp["rec_template_id"].dropna().astype(str))
        # Legacy fallback: rows logged from a template BEFORE rec_template_id
        # links existed. Restrict to recurring-flagged rows so a random manual
        # expense with the same description+amount can't hide the reminder.
        legacy = m_exp
        if "recurring" in m_exp.columns:
            legacy = m_exp[m_exp["recurring"] == True]
        desc_amounts = set(zip(legacy["description"].str.strip().str.lower(),
                               legacy["amount_eur"].round(2)))

    unlogged = []
    for _, row in active.iterrows():
        tid = str(row.get("id"))
        key = (str(row["description"]).strip().lower(),
               round(float(row["amount_eur"]) if pd.notna(row["amount_eur"]) else 0.0, 2))
        if tid in template_ids or key in desc_amounts:
            continue
        unlogged.append(row)
    return unlogged


def compute_salary_cycle(today: _date, salary_day: int = 10,
                         latest_salary: _date | None = None) -> tuple[_date, _date]:
    """Return (period_start, period_end) for a salary cycle.

    The cycle starts on the latest salary. If that cycle has ended because the
    next salary is not logged yet, it moves on by whole months until it
    contains today."""
    def _clamped(y, m):
        return _date(y, m, min(salary_day, calendar.monthrange(y, m)[1]))

    if latest_salary is not None:
        period_start = latest_salary
        for back in (0, 1):
            year, month = divmod(today.year * 12 + today.month - 1 - back, 12)
            start = _date(year, month + 1, min(
                latest_salary.day, calendar.monthrange(year, month + 1)[1]))
            if latest_salary < start <= today:
                period_start = start
                break
    elif today.day >= salary_day:
        period_start = _clamped(today.year, today.month)
    elif today.month > 1:
        period_start = _clamped(today.year, today.month - 1)
    else:
        period_start = _clamped(today.year - 1, 12)

    next_m  = period_start.month + 1 if period_start.month < 12 else 1
    next_y  = period_start.year if period_start.month < 12 else period_start.year + 1
    last_day = calendar.monthrange(next_y, next_m)[1]
    period_end = _date(next_y, next_m, min(period_start.day, last_day)) - _td(days=1)
    return period_start, period_end
