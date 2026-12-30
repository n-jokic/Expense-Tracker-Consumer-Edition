"""services/day_rates.py — the exchange rate of each day (table daily_rates).

The daily jobs fill the table. A conversion only reads it, so an expense can be
saved, imported or synced without internet. The rates are the official ones of
the ECB and, for RSD and BAM, of the National Bank of Serbia.
"""

from __future__ import annotations

from datetime import date, timedelta

HISTORY_START = date(2015, 1, 1)
# Longer than any run of bank holidays. An older rate counts as missing, so
# that a table that is no longer filled cannot give wrong values in silence.
MAX_RATE_AGE_DAYS = 14


def rates_of_day(day) -> dict[str, float]:
    """The stored rates of ``day``, or of the last earlier day that has one.

    Empty for today and later: the latest rates of the user are for these days."""
    import db
    if day is None or day >= date.today():
        return {}
    with db.get_session() as session:
        rows = session.query(db.DailyRate).filter(
            db.DailyRate.day <= day,
            db.DailyRate.day >= day - timedelta(days=MAX_RATE_AGE_DAYS),
        ).order_by(db.DailyRate.day)
        return {row.currency: row.rate for row in rows}  # the last day wins


def uses_latest_rate(currency: str, day) -> bool:
    """True when an expense of an earlier day has no rate of that day."""
    return (currency != "EUR" and day is not None and day < date.today()
            and currency not in rates_of_day(day))


def latest_rate_note(currency: str, day) -> str | None:
    if not uses_latest_rate(currency, day):
        return None
    return (f"There is no {currency} exchange rate for {day}, so the EUR value "
            "uses the latest rate.")


def update_history() -> None:
    """Load the missing days, one year per request. A failed request raises;
    the next run continues after the last stored day."""
    import db
    from rates import HISTORY_PROVIDERS, fetch_history
    from sqlalchemy import func, text

    for provider, currencies in HISTORY_PROVIDERS.items():
        with db.get_session() as session:
            newest = session.query(func.max(db.DailyRate.day)).filter(
                db.DailyRate.currency.in_(currencies)).scalar()
        start = newest + timedelta(days=1) if newest else HISTORY_START
        while start <= date.today():
            end = min(date(start.year, 12, 31), date.today())
            rows = fetch_history(provider, currencies, start, end)
            if rows:
                with db.get_session() as session:
                    session.execute(text(
                        "INSERT INTO daily_rates (day, currency, rate) "
                        "VALUES (:day, :currency, :rate) ON CONFLICT DO NOTHING"),
                        rows)
            start = end + timedelta(days=1)
