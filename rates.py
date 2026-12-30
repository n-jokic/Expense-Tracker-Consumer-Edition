"""
rates.py — Live exchange-rate refresh from free public APIs.

Rates are always stored in user_settings.currency_rates together with a
rates_updated_at timestamp (last known value survives any network failure).
The daily jobs refresh them when they are older than RATES_MAX_AGE_DAYS (or
were never fetched); services/settings_commands.py saves the result.
fetch_history gives the rates of earlier days, for services/day_rates.py.
"""

import json
import logging
import math
import urllib.request
from datetime import datetime, date

from utils import SUPPORTED_CURRENCIES

logger = logging.getLogger(__name__)

RATES_MAX_AGE_DAYS = 3
FRANKFURTER_URL = "https://api.frankfurter.app/latest?from=EUR"
OPEN_ER_URL     = "https://open.er-api.com/v6/latest/EUR"
HISTORY_URL     = "https://api.frankfurter.dev/v2/providers/{}/rates"
# Official rates by day. The ECB has no RSD and no BAM, the National Bank of
# Serbia has both.
HISTORY_PROVIDERS = {
    "ecb": ("USD", "GBP", "CHF", "HRK", "HUF", "RON", "BGN", "PLN", "CZK"),
    "nbs": ("RSD", "BAM"),
}


def _open(url: str, timeout: int):
    req = urllib.request.Request(
        url, headers={"User-Agent": "ExpenseTracker/1.0 (+local personal app)"})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_live_rates(timeout: int = 3) -> dict | None:
    """Fetch current EUR-based rates for the app's supported currencies.

    Frankfurter (ECB data) is the primary source; open.er-api.com covers the
    currencies ECB doesn't publish (RSD, BAM, ...). Returns {code: rate} or
    None when nothing usable was retrieved.
    """
    rates = {}
    try:
        with _open(FRANKFURTER_URL, timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        rates.update(data.get("rates", {}))
    except Exception as e:
        logger.warning("Frankfurter fetch failed: %s", e)

    missing = [c for c in SUPPORTED_CURRENCIES if c != "EUR"
               and not (isinstance(rates.get(c), (int, float)) and rates.get(c) > 0)]
    if missing:
        try:
            with _open(OPEN_ER_URL, timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            if data.get("result") == "success":
                rates.update(data.get("rates", {}))
        except Exception as e:
            logger.warning("open.er-api fetch failed: %s", e)

    out = {"EUR": 1.0}
    for code in SUPPORTED_CURRENCIES:
        if code == "EUR":
            continue
        v = rates.get(code)
        if isinstance(v, (int, float)) and v > 0:
            out[code] = float(v)
    return out if len(out) > 1 else None


def fetch_history(provider: str, currencies, start: date, end: date,
                  timeout: int = 30) -> list[dict]:
    """The rates of every published day from start to end, 1 EUR = rate."""
    url = (f"{HISTORY_URL.format(provider)}?base=EUR&quotes={','.join(currencies)}"
           f"&from={start}&to={end}")
    with _open(url, timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return [{"day": date.fromisoformat(row["date"]).isoformat(),
             "currency": row["quote"], "rate": float(row["rate"])}
            for row in data
            if row["quote"] in currencies and math.isfinite(row["rate"])
            and row["rate"] > 0]


def rates_are_stale(settings: dict) -> bool:
    """True when rates were never fetched or are RATES_MAX_AGE_DAYS old."""
    updated = settings.get("rates_updated_at")
    if updated is None:
        return True
    if isinstance(updated, datetime):
        d = updated.date()
    elif isinstance(updated, date):
        d = updated
    else:
        try:
            d = datetime.fromisoformat(str(updated)).date()
        except Exception:
            return True
    return (date.today() - d).days >= RATES_MAX_AGE_DAYS
