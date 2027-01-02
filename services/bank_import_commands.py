"""services/bank_import_commands.py — bank statement import + categorization
suggestions. PDF parsing is delegated to pdf_import.

Semantic choices kept from the legacy import (documented per the slice):
* Per-row independence: a row that fails validation, is a duplicate, or
  raises during its write is counted and skipped — the loop continues and
  there is NO batch rollback. Individual row writes use SAVEPOINTs
  (``session.begin_nested``) so one poisoned row cannot roll back the
  already-imported rows of the same batch.
* Unknown/blank currency: blank/NaN -> EUR; an unknown code never converts
  1:1 — the row is flagged and skipped. A file that does not name its currency
  gets ``currency_source`` "unknown" in the preview, and the Import page asks
  for it (NJO-194).
* Money is recomputed SERVER-side via domain.money.to_eur semantics; the
  client never supplies amount_eur.
* No undo tokens: the legacy import had none.

Write path: this service OWNS the batch write. It goes through the same
expense-write helper the other commands use (db._add_expense_in_session, the
core of services/commands.add_expense and legacy db.add_expense) with one
transaction, one audit CREATE per row and ONE revision bump for the whole
batch, plus claim-first durable idempotency via db._claim_idempotency
(same table/semantics as services/dashboard_commands.py).
"""

from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
from collections import Counter
from datetime import date as _date, datetime as _datetime
from functools import lru_cache

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  store_result_on_marker)

MAX_UPLOAD_MB = 20
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

IMPORT_OPERATION = "import.apply"

_NORM_DESC_RE = re.compile(r"\s+")


# ── Typed errors (dashboard_commands style: status + wire detail) ────────────

class ImportCommandError(Exception):
    """A bank-import request was rejected. ``status`` is the HTTP status the
    route module maps it to and ``detail`` the exact envelope payload."""

    status = 400

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "bank import rejected")
        self.detail = dict(detail)


class ImportFileInvalid(ImportCommandError):
    status = 400


class ImportIdempotencyUnknownOutcome(ImportCommandError):
    status = 409


class ImportTooLarge(ImportCommandError):
    status = 413


class ImportUnsupportedType(ImportCommandError):
    status = 415


# ── Keyword-based auto-categorisation ────────────────

# Whole words only, so plural forms, other endings and names written as one
# word ("glovoapp") are entries of their own. The first match wins.
KEYWORD_MAP = {
    # Groceries
    "lidl":           ("Groceries", "Groceries"),
    "kaufland":       ("Groceries", "Groceries"),
    "carrefour":      ("Groceries", "Groceries"),
    "mega image":     ("Groceries", "Groceries"),
    "penny":          ("Groceries", "Groceries"),
    "aldi":           ("Groceries", "Groceries"),
    "rewe":           ("Groceries", "Groceries"),
    "edeka":          ("Groceries", "Groceries"),
    "tesco":          ("Groceries", "Groceries"),
    "supermarket":    ("Groceries", "Groceries"),
    "supermarkets":  ("Groceries", "Groceries"),
    "grocery":        ("Groceries", "Groceries"),
    # Dining Out
    "mcdonald":       ("Dining Out", "Restaurants & Takeaway"),
    "mcdonalds":     ("Dining Out", "Restaurants & Takeaway"),
    "kfc":            ("Dining Out", "Restaurants & Takeaway"),
    "burger king":    ("Dining Out", "Restaurants & Takeaway"),
    "subway":         ("Dining Out", "Restaurants & Takeaway"),
    "pizza":          ("Dining Out", "Restaurants & Takeaway"),
    "pizzas":        ("Dining Out", "Restaurants & Takeaway"),
    "restaurant":     ("Dining Out", "Restaurants & Takeaway"),
    "restaurants":   ("Dining Out", "Restaurants & Takeaway"),
    "restaurante":   ("Dining Out", "Restaurants & Takeaway"),
    "wolt":           ("Dining Out", "Food Delivery"),
    "glovo":          ("Dining Out", "Food Delivery"),
    "glovoapp":      ("Dining Out", "Food Delivery"),
    "bolt food":      ("Dining Out", "Food Delivery"),
    "deliveroo":      ("Dining Out", "Food Delivery"),
    "starbucks":      ("Dining Out", "Coffee & Snacks"),
    "costa":          ("Dining Out", "Coffee & Snacks"),
    "cafe":           ("Dining Out", "Coffee & Snacks"),
    "cafes":         ("Dining Out", "Coffee & Snacks"),
    "cafeteria":     ("Dining Out", "Coffee & Snacks"),
    "coffee":         ("Dining Out", "Coffee & Snacks"),
    "coffeeshop":    ("Dining Out", "Coffee & Snacks"),
    # Transport
    "uber":           ("Transport", "Taxi / Uber"),
    "ubereats":      ("Transport", "Taxi / Uber"),
    "bolt":           ("Transport", "Taxi / Uber"),
    "cabify":         ("Transport", "Taxi / Uber"),
    "petrol":         ("Transport", "Fuel"),
    "fuel":           ("Transport", "Fuel"),
    "fuels":         ("Transport", "Fuel"),
    "benzina":        ("Transport", "Fuel"),
    "benzinarie":    ("Transport", "Fuel"),
    "rompetrol":      ("Transport", "Fuel"),
    "omv":            ("Transport", "Fuel"),
    "shell":          ("Transport", "Fuel"),
    "bp":            ("Transport", "Fuel"),
    "metrorex":       ("Transport", "Public Transit"),
    "stb":            ("Transport", "Public Transit"),
    "transit":        ("Transport", "Public Transit"),
    "parking":        ("Transport", "Parking"),
    "parkinga":      ("Transport", "Parking"),
    "parkingservis": ("Transport", "Parking"),
    # Housing & Utilities
    "rent":           ("Housing & Utilities", "Rent / Mortgage"),
    "chiria":         ("Housing & Utilities", "Rent / Mortgage"),
    "mortgage":       ("Housing & Utilities", "Rent / Mortgage"),
    "mortgages":     ("Housing & Utilities", "Rent / Mortgage"),
    "electrica":      ("Housing & Utilities", "Electricity"),
    "enel":           ("Housing & Utilities", "Electricity"),
    "electricity":    ("Housing & Utilities", "Electricity"),
    "gas":            ("Housing & Utilities", "Gas & Heating"),
    "srbijagas":     ("Housing & Utilities", "Gas & Heating"),
    "beogas":        ("Housing & Utilities", "Gas & Heating"),
    "erdgas":        ("Housing & Utilities", "Gas & Heating"),
    "water":          ("Housing & Utilities", "Water"),
    "internet":       ("Housing & Utilities", "Internet & Phone"),
    "interneta":     ("Housing & Utilities", "Internet & Phone"),
    "digi":           ("Housing & Utilities", "Internet & Phone"),
    "orange":         ("Housing & Utilities", "Internet & Phone"),
    "vodafone":       ("Housing & Utilities", "Internet & Phone"),
    "telekom":        ("Housing & Utilities", "Internet & Phone"),
    "telekoma":      ("Housing & Utilities", "Internet & Phone"),
    "telekomunikacije":("Housing & Utilities", "Internet & Phone"),
    # Health
    "gym":            ("Health", "Gym & Fitness"),
    "gyms":          ("Health", "Gym & Fitness"),
    "fitness":        ("Health", "Gym & Fitness"),
    "world class":    ("Health", "Gym & Fitness"),
    "pharmacy":       ("Health", "Pharmacy"),
    "farmacia":       ("Health", "Pharmacy"),
    "catena":         ("Health", "Pharmacy"),
    "sensiblu":       ("Health", "Pharmacy"),
    "doctor":         ("Health", "Doctor / Specialist"),
    "doctors":       ("Health", "Doctor / Specialist"),
    "dentist":        ("Health", "Dental"),
    "dentists":      ("Health", "Dental"),
    "dental":         ("Health", "Dental"),
    "dentalna":      ("Health", "Dental"),
    # Entertainment
    "netflix":        ("Entertainment", "Streaming Services"),
    "spotify":        ("Entertainment", "Streaming Services"),
    "hbo":            ("Entertainment", "Streaming Services"),
    "hbomax":        ("Entertainment", "Streaming Services"),
    "disney":         ("Entertainment", "Streaming Services"),
    "disneyplus":    ("Entertainment", "Streaming Services"),
    "amazon prime":   ("Entertainment", "Streaming Services"),
    "apple tv":       ("Entertainment", "Streaming Services"),
    "cinema":         ("Entertainment", "Cinema & Theater"),
    "cinemas":       ("Entertainment", "Cinema & Theater"),
    "cinematograf":  ("Entertainment", "Cinema & Theater"),
    "movie":          ("Entertainment", "Cinema & Theater"),
    "movies":        ("Entertainment", "Cinema & Theater"),
    "theater":        ("Entertainment", "Cinema & Theater"),
    "theaters":      ("Entertainment", "Cinema & Theater"),
    "concert":        ("Entertainment", "Concerts & Events"),
    "concerts":      ("Entertainment", "Concerts & Events"),
    "festival":       ("Entertainment", "Concerts & Events"),
    "festivals":     ("Entertainment", "Concerts & Events"),
    "steam":          ("Entertainment", "Hobbies"),
    "steamgames":    ("Entertainment", "Hobbies"),
    "steampowered":  ("Entertainment", "Hobbies"),
    "playstation":    ("Entertainment", "Hobbies"),
    "playstationnetwork":("Entertainment", "Hobbies"),
    "xbox":           ("Entertainment", "Hobbies"),
    # Shopping
    "zara":           ("Shopping", "Clothing & Accessories"),
    "h&m":            ("Shopping", "Clothing & Accessories"),
    "mango":          ("Shopping", "Clothing & Accessories"),
    "clothing":       ("Shopping", "Clothing & Accessories"),
    "haircut":        ("Shopping", "Haircut & Grooming"),
    "haircuts":      ("Shopping", "Haircut & Grooming"),
    "salon":          ("Shopping", "Haircut & Grooming"),
    "salons":        ("Shopping", "Haircut & Grooming"),
    # Subscriptions & Software
    "adobe":          ("Subscriptions & Software", "Subscriptions & Software"),
    "microsoft":      ("Subscriptions & Software", "Subscriptions & Software"),
    "google":         ("Subscriptions & Software", "Subscriptions & Software"),
    "dropbox":        ("Subscriptions & Software", "Subscriptions & Software"),
    # Fees & Taxes
    "tax":            ("Fees & Taxes", "Taxes & Fees"),
    "taxes":         ("Fees & Taxes", "Taxes & Fees"),
    "taxe":          ("Fees & Taxes", "Taxes & Fees"),
    "taxa":          ("Fees & Taxes", "Taxes & Fees"),
    "anaf":           ("Fees & Taxes", "Taxes & Fees"),
    # Loans & Debt
    "loan payment":   ("Loans & Debt", "Loan Repayment"),
    "loan payments": ("Loans & Debt", "Loan Repayment"),
    "installment":    ("Loans & Debt", "Loan Repayment"),
    "installments":  ("Loans & Debt", "Loan Repayment"),
    "kredit":         ("Loans & Debt", "Loan Repayment"),
    "kredita":       ("Loans & Debt", "Loan Repayment"),
    "krediti":       ("Loans & Debt", "Loan Repayment"),
    "kreditna":      ("Loans & Debt", "Loan Repayment"),
    "kreditne":      ("Loans & Debt", "Loan Repayment"),
    "kreditni":      ("Loans & Debt", "Loan Repayment"),
    "kreditkarte":   ("Loans & Debt", "Loan Repayment"),
    "credit card":    ("Loans & Debt", "Credit Card"),
    "credit cards":  ("Loans & Debt", "Credit Card"),
    "mastercard":     ("Loans & Debt", "Credit Card"),
    "visa":           ("Loans & Debt", "Credit Card"),
    "interest":       ("Loans & Debt", "Interest"),
}


def categorize_expense(description: str) -> tuple[str, str]:
    """Return (category, subcategory) of the first keyword in the text that has
    no letter directly before or after it (digits and symbols are allowed)."""
    # NFC: "š" can also arrive as "s" + a separate mark, which is no letter.
    text = unicodedata.normalize("NFC", description).lower()
    for keyword, (cat, subcat) in KEYWORD_MAP.items():
        for found in re.finditer(re.escape(keyword), text):
            start, end = found.span()
            if not (text[start - 1:start].isalpha() or text[end:end + 1].isalpha()):
                return cat, subcat
    return "Other", "Miscellaneous"


# ── Format detection & normalisation ────────────────

# Header words of generic files (English, German, Serbian in both scripts),
# matched on the lower-case name with "_" read as a space.
_BALANCE_HEADER = re.compile(r"balan|saldo|stanje|kontostand|салдо|стање")
_DATE_HEADER = re.compile(
    r"(?<!up)date|datum|buchungstag|wertstellung|^valuta$|датум|^валута$")
_DEBIT_HEADER = re.compile(
    r"debit(?!or)|withdraw|\b(?:paid|money) out\b|soll|belast|lastschrift|"
    r"ausgang|abgang|isplat|zaduž|zaduz|duguje|na teret|"
    r"исплат|задуж|дугује|на терет")
_CREDIT_HEADER = re.compile(
    r"credit(?!or)|deposit|\b(?:paid|money) in\b|haben|gutschrift|"
    r"eingang|zugang|uplat|odobren|potraž|potraz|u korist|"
    r"уплат|одобрењ|потраж|у корист")
_NOT_MONEY_HEADER = re.compile(
    r"account|\bcard\b|limit|number|\bname|\btype\b|descr|"
    r"kontonummer|\bkonto\b|(?<!sa )(?<!na )ra[čc]un|broj|naziv|svrha|opis|"
    r"uplatila|uplatioc|(?<!са )(?<!на )рачун|број|назив|сврха|опис|уплатила|уплатиоц")
# "Valuta" can also be the value date, so these count as a currency column only
# when the values are currency codes.
_CURRENCY_HEADER = re.compile(r"valuta|валута|währung|waehrung|moneta")
_CURRENCY_NAME = re.compile(rf"currency|{_CURRENCY_HEADER.pattern}")
_AMOUNT_HEADER = re.compile(
    r"amount|value|sum|total|bedrag|betrag|umsatz|iznos|износ|"
    r"kwota|montant")


def detect_bank_format(df) -> str:
    cols = [c.lower() for c in df.columns]
    if "started date" in cols:
        return "revolut"
    if "amount (eur)" in cols or ("payee" in cols and "amount (eur)" in " ".join(cols)):
        return "n26"
    if "source amount" in cols or "source currency" in cols:
        return "wise"
    return "generic"


def _pick(df, names, fallback_idx: int):
    """Return the first matching column, else the column at fallback_idx (safe)."""
    import pandas as pd
    for n in names:
        if n in df.columns:
            return df[n]
    if df.shape[1] > fallback_idx:
        return df.iloc[:, fallback_idx]
    return pd.Series(index=df.index, dtype=object)


_DASHES = re.compile("[−–—]")
_DEBIT_NOTATION = re.compile(  # (12.50) and 12.50-
    r"\(\s*(\d(?:[\d.,\s]*\d)?)\s*\)|(\d(?:[\d.,\s]*\d)?)\s*-")
# Three digits after the last sign, as in "1 234,567", stay unread: they can be
# decimals or thousands.
_SPACE_THOUSANDS = re.compile(r"[+-]?\s*\d{1,3}(?:\s\d{3})+(?:[.,]\d{1,2})?")


def _plain_number(text: str) -> str:
    """Write "1 234,56", "−12,50", "(12,50)" and "12,50-" with a leading "-"
    and no spaces (NJO-146). Other text only loses the spaces around it.

    An amount with a currency stays unread: the row would get the currency of
    the statement, which can be a different one."""
    text = _DASHES.sub("-", text).strip()
    debit = _DEBIT_NOTATION.fullmatch(text)
    if debit:
        text = "-" + (debit[1] or debit[2])
    if _SPACE_THOUSANDS.fullmatch(text):
        text = "".join(text.split())
    return text


def _has_amount_text(series):
    """True for each cell that is not empty. A dash alone means empty."""
    return series.notna() & ~series.map(lambda v: _plain_number(str(v))).isin(["", "-"])


def _number_pattern(decimal: str, thousands: str):
    """Matches a number that can only be written with this decimal separator."""
    return re.compile(
        rf"[+-]?\s*(?:\d{{1,3}}(?:{thousands}\d{{3}})+{decimal}\d+"  # 1,234.56
        rf"|\d{{1,3}}(?:{thousands}\d{{3}}){{2,}}"                   # 1,234,567
        rf"|\d*{decimal}(?:\d{{1,2}}|\d{{4,}})"                     # 12.50
        rf"|(?:0\d*|\d{{4,}}){decimal}\d{{3}})")                    # 0.125, 1234.567


_DOT_DECIMAL = _number_pattern(r"\.", ",")
_COMMA_DECIMAL = _number_pattern(",", r"\.")
_UNCLEAR_DOT = re.compile(r"[+-]?\s*[1-9]\d{0,2}\.\d{3}")  # 12.345


def _dot_is_decimal(amounts, balances, bank_format: str) -> bool:
    """Decide from the whole file if "12.345" is 12.345 (True) or 12,345.

    Raises ImportFileInvalid when the file gives reasons for both."""
    texts = [_plain_number(v) for col in amounts for v in col if isinstance(v, str)]
    balance_texts = [_plain_number(v) for col in balances for v in col if isinstance(v, str)]
    dot = any(_DOT_DECIMAL.fullmatch(t) for t in texts)
    comma = any(_COMMA_DECIMAL.fullmatch(t) for t in texts + balance_texts)
    unclear = next((t for t in texts if _UNCLEAR_DOT.fullmatch(t)), None)
    if unclear is None or (dot and not comma):
        return dot
    if comma and not dot:
        return False
    if not dot and bank_format != "generic":
        return True  # Revolut, N26 and Wise write a dot for decimals.
    if not dot and not any(_DOT_DECIMAL.fullmatch(t) for t in balance_texts):
        return False
    raise ImportFileInvalid({
        "code": "IMPORT_FILE_INVALID",
        "message": f"The amount {unclear} is not clear: the dot can separate "
                   "thousands or decimals, because the file uses more than one "
                   "number format. Write all amounts in the same format, with "
                   "two decimals, and try again.",
        "details": None})


def _to_numeric_locale(series, dot_decimal: bool = False):
    """Locale-aware numeric parsing: handles '12,50', '1.234,56', '1,234.56'
    and Serbian dot-thousands '1.234' (= 1234, or 1.234 with dot_decimal).
    _plain_number lists the other notations that are read.

    Per-value heuristic: each token is examined independently so a column
    mixing '1.200' (thousands) with '1.50' (decimal) parses correctly.
    EU fallback is kept but applied per-value, never column-wide."""
    import pandas as pd

    def _pure_dot_thousands(v):
        if not isinstance(v, str):
            return False
        t = v.strip()
        if not t or "," in t or "." not in t:
            return False
        sign = ""
        if t[0] in "+-":
            sign = t[0]
            t = t[1:]
        groups = t.split(".")
        return (len(groups) >= 2
                and all(len(g) == 3 for g in groups[1:])
                and groups[0].isdigit())

    def _pure_comma_thousands(v):
        if not isinstance(v, str):
            return False
        t = v.strip()
        if not t or "." in t or "," not in t:
            return False
        sign = ""
        if t[0] in "+-":
            sign = t[0]
            t = t[1:]
        groups = t.split(",")
        return (len(groups) >= 2
                and all(len(g) == 3 for g in groups[1:])
                and groups[0].isdigit())

    def conv(v):
        if not isinstance(v, str):
            return v
        s = _plain_number(v)
        if not s:
            return v
        sign = ""
        if s[0] in "+-":
            sign = s[0]
            s = s[1:].strip()
        if _pure_dot_thousands(s) and not (dot_decimal and s.count(".") == 1):
            return sign + s.replace(".", "")
        if _pure_comma_thousands(s):
            return sign + s.replace(",", "")
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):   # EU: dots are thousands
                s = s.replace(".", "").replace(",", ".")
            else:                             # US: commas are thousands
                s = s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        return sign + s

    alt = pd.to_numeric(series.map(conv), errors="coerce")
    num = pd.to_numeric(series, errors="coerce")
    return alt.fillna(num)


def _parse_date_series(series):
    """Parse a raw date column with the same heuristics as the PDF parser:
    ISO first, then day-first with a day>12 ambiguity heuristic (avoids
    silently reading '05/02/2025' as May 2)."""
    from pdf_import import _parse_date_token
    return series.map(lambda v: _parse_date_token(v) if isinstance(v, str) else v)


def _clean_currency(series):
    """Normalise a currency column: strip/upper-case and "din" as RSD, leaving
    missing cells EMPTY (""). The statement-currency fill uses these blanks, and
    _to_eur_amount treats a still-blank cell as EUR as a final safety net."""
    import pandas as pd
    return (series.fillna("")
            .astype(str)
            .str.strip()
            .str.upper()
            .replace({"DIN": "RSD", "DIN.": "RSD"}))


def _currency_columns(df, names: dict) -> list:
    """The columns that can hold the currency of the amount, best first."""
    columns = []
    for c, name in names.items():
        if re.search(r"\borig|foreign", name):  # of a purchase abroad
            continue
        if _CURRENCY_HEADER.search(name):
            # A code without a rate is allowed: the review flags its row.
            codes = {v for v in _clean_currency(df[c]) if v}
            if not codes or not all(re.fullmatch("[A-Z]{3}", code) for code in codes):
                continue
        elif "currency" not in name:
            continue
        columns.append(c)
    return sorted(columns, key=lambda c: not _CURRENCY_NAME.fullmatch(names[c].strip()))


def normalize_bank_csv(df, bank_format: str):
    """Return DataFrame with columns: date, description, amount, currency.

    ``attrs["unreadable"]`` is the number of rows that were left out because
    the date or the amount could not be read, without those with no amount.
    ``attrs["sign_known"]`` is True when a credit column, or the Revolut format,
    shows which rows are incoming payments (NJO-139).
    ``attrs["currency_source"]`` is "text" when a header names the currency of
    the amounts, as in "Amount (EUR)", else "column".

    Raises ImportFileInvalid for a file that it cannot parse."""
    import pandas as pd
    from ingestion.receipt.currency_extractor import currencies_in
    sign_known = bank_format == "revolut"
    currency_source = "text" if bank_format == "n26" else "column"
    try:
        if bank_format == "revolut":
            out = pd.DataFrame()
            out["date"]        = _parse_date_series(_pick(df, ["Started Date"], 0))
            out["description"] = _pick(df, ["Description"], 2).fillna("").astype(str)
            amt = _pick(df, ["Amount"], 5)
            out["amount"]      = _to_numeric_locale(
                amt, _dot_is_decimal([amt], [], bank_format))
            has_amount = _has_amount_text(amt)
            out["currency"]    = (_clean_currency(df["Currency"])
                                  if "Currency" in df.columns
                                  else pd.Series([""] * len(df)))

        elif bank_format == "n26":
            out = pd.DataFrame()
            out["date"]        = _parse_date_series(_pick(df, ["Date"], 0))
            out["description"] = _pick(df, ["Payee", "Partner Name"], 1).fillna("").astype(str)
            amt_col = next((c for c in df.columns if "amount" in c.lower()), None)
            amt = df[amt_col] if amt_col is not None else (
                df.iloc[:, -1] if df.shape[1] else pd.Series(dtype=object))
            out["amount"]      = _to_numeric_locale(
                amt, _dot_is_decimal([amt], [], bank_format))
            has_amount = _has_amount_text(amt)
            out["currency"]    = "EUR"

        elif bank_format == "wise":
            out = pd.DataFrame()
            out["date"]        = _parse_date_series(_pick(df, ["Date"], 0))
            out["description"] = _pick(df, ["Description"], 2).fillna("").astype(str)
            amt = _pick(df, ["Source amount (after fees)", "Amount"], 3)
            out["amount"]      = _to_numeric_locale(
                amt, _dot_is_decimal([amt], [], bank_format))
            has_amount = _has_amount_text(amt)
            out["currency"]    = (_clean_currency(df["Source currency"])
                                  if "Source currency" in df.columns
                                  else pd.Series([""] * len(df)))

        else:  # generic
            out = pd.DataFrame()
            names = {c: str(c).lower().replace("_", " ") for c in df.columns}
            balance = [c for c in names if _BALANCE_HEADER.search(names[c])]
            currencies = _currency_columns(df, names)
            dates = [c for c in names
                     if _DATE_HEADER.search(names[c]) and c not in currencies]
            numbers = {c: _to_numeric_locale(df[c]) for c in names
                       if c not in balance and c not in dates}
            # Columns that can hold money: no balance, no "Value date", no
            # column with only text such as D/C flags, and for debit/credit
            # no "Credit account" or "Svrha uplate" either.
            money = [c for c in numbers
                     if numbers[c].notna().any() or df[c].isna().all()]
            sided = [c for c in money if not _NOT_MONEY_HEADER.search(names[c])]
            debits = [c for c in sided if _DEBIT_HEADER.search(names[c])]
            credits = [c for c in sided if _CREDIT_HEADER.search(names[c])]
            debit_col = next((c for c in debits if c not in credits), None)
            credit_col = next((c for c in credits if c not in debits), None)
            plain = [c for c in money if c not in debits and c not in credits
                     and _AMOUNT_HEADER.search(names[c])]

            single = plain or debits or credits

            if (debit_col is not None and credit_col is not None
                    and (numbers[debit_col].notna().any()
                         or numbers[credit_col].notna().any())):
                dot_decimal = _dot_is_decimal(
                    [df[debit_col], df[credit_col]], [df[c] for c in balance], bank_format)
                debit = _to_numeric_locale(df[debit_col], dot_decimal)
                credit = _to_numeric_locale(df[credit_col], dot_decimal)
                # Some banks already write the debits with a minus. The
                # majority decides, because a reversal has the other sign.
                if (debit > 0).sum() >= (debit < 0).sum():
                    debit = -debit
                # An empty cell counts as 0; two empty cells stay empty.
                amount = credit.add(debit, fill_value=0)
                has_debit = _has_amount_text(df[debit_col])
                has_credit = _has_amount_text(df[credit_col])
                has_amount = has_debit | has_credit
                # "€5,00" beside "0,00" is an unread amount and not 0.
                amount = amount.mask((amount == 0) & (
                    (has_debit & debit.isna()) | (has_credit & credit.isna())))
                sign_known = True
                amount_cols = [debit_col, credit_col]
            elif single:
                amount_col = next((c for c in single if numbers[c].notna().any()),
                                  single[0])
                amount = _to_numeric_locale(df[amount_col], _dot_is_decimal(
                    [df[amount_col]], [df[c] for c in balance], bank_format))
                has_amount = _has_amount_text(df[amount_col])
                sign_known = amount_col in credits and amount_col not in debits
                amount_cols = [amount_col]
            else:
                raise ImportFileInvalid({
                    "code": "IMPORT_FILE_INVALID",
                    "message": "Could not find an amount column with numbers. The file needs "
                               "a column such as Amount, or separate columns "
                               "such as Debit and Credit.",
                    "details": None})

            date_col = next((c for c in df.columns if "date" in c.lower()),
                            dates[0] if dates else df.columns[0])
            desc_col = next((c for c in df.columns
                             if any(x in c.lower() for x in ["desc", "payee", "merchant",
                                                             "name", "detail"])), None)
            if desc_col is None:
                # The second column, unless it is a date, a balance or an amount.
                used = {date_col, *dates, *balance, *debits, *credits, *plain, *currencies}
                desc_col = next((c for c in df.columns[1:] if c not in used),
                                next((c for c in df.columns if c not in used),
                                     df.columns[1] if df.shape[1] > 1 else None))
            out["date"] = _parse_date_series(df[date_col])
            out["description"] = (df[desc_col].fillna("").astype(str)
                                  if desc_col else pd.Series(dtype=object))
            out["amount"] = amount
            header_codes = currencies_in(" ".join(names[c] for c in amount_cols))
            if len(header_codes) == 1:
                out["currency"] = header_codes.pop()
                currency_source = "text"
            elif currencies and (
                    _CURRENCY_NAME.fullmatch(names[currencies[0]].strip())
                    or all(_clean_currency(df[c]).equals(_clean_currency(df[currencies[0]]))
                           for c in currencies)):
                out["currency"] = _clean_currency(df[currencies[0]])
            else:  # no column, or several that do not agree
                out["currency"] = ""

        out["has_amount"] = has_amount
        clean = _sanitize_normalized_frame(out)
        unreadable = int(has_amount.sum() - clean["has_amount"].sum())
        clean = clean.drop(columns="has_amount")
        clean.attrs["unreadable"] = unreadable
        clean.attrs["sign_known"] = sign_known
        clean.attrs["currency_source"] = currency_source
        return clean
    except ImportCommandError:
        raise
    except Exception as e:
        raise ImportFileInvalid({
            "code": "IMPORT_FILE_INVALID",
            "message": f"Could not parse the file: {e}. Please check the format.",
            "details": None})


def _sanitize_normalized_frame(frame):
    """Drop unusable rows exactly like the legacy dropna, extended: date cells
    that cannot be coerced (integers, Excel serials — anything pd.Timestamp
    would have turned into NaT) and non-finite amounts ("inf", "1e400") are
    treated exactly like NaN so such rows are dropped instead of poisoning
    the preview/response model (legacy dropna parity)."""
    import numpy as np
    frame = frame.copy()
    if "date" in frame.columns:
        frame["date"] = frame["date"].map(_as_date)
    if "amount" in frame.columns:
        frame["amount"] = frame["amount"].where(
            frame["amount"].map(lambda v: isinstance(v, (int, float))
                                and not isinstance(v, bool)
                                and math.isfinite(v)))
    return frame.dropna(subset=["date", "amount"])


def _to_eur_amount(amount: float, currency, rates: dict) -> float:
    """Convert a bank row amount to its EUR base value.

    NaN/blank currency is treated as EUR. A non-empty currency with no rate
    returns NaN so the row is flagged/skipped instead of silently passing
    through at 1:1."""
    import pandas as pd
    if pd.isna(currency):
        cur = "EUR"
    else:
        cur = str(currency).strip().upper()
    if not cur:
        cur = "EUR"
    if cur == "EUR":
        return round(float(amount), 4)
    r = rates.get(cur)
    if r:
        return round(float(amount) / r, 4)
    return float("nan")


def _rates_by_day(latest: dict):
    """The rates of a day over the latest rates. Many rows share a day, so
    each day is read once."""
    from services.day_rates import rates_of_day

    @lru_cache(maxsize=None)
    def rates(day) -> dict:
        return {**latest, **rates_of_day(day)}
    return rates


# ── Dup keys, row validation, suggestions ─────────────────────────────────────

def _norm_desc(description) -> str:
    return _NORM_DESC_RE.sub(" ", str(description)).strip().lower()


def _as_date(value):
    """Coerce a row date to datetime.date (None when unparseable)."""
    if isinstance(value, _datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return _datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _dup_key(date_value, description, amount, currency):
    """Canonical duplicate key: (date, whitespace-normalized lowercased
    description, original amount@2dp, original currency). The EUR value is not
    part of it, because it changes with the exchange rate (NJO-135)."""
    d = _as_date(date_value)
    if d is None:
        return None
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    cur = _clean_nan_text(currency).strip().upper() or "EUR"
    return (d, _norm_desc(description), round(value, 2), cur)


def _take_tracked(tracked: Counter, key) -> bool:
    """True when a tracked expense matches this file row. Each expense matches
    one row only, so equal rows are counted and not merged."""
    if key is None or tracked[key] <= 0:
        return False
    tracked[key] -= 1
    return True


def _clean_nan_text(value) -> str:
    """Legacy NaN-description rule: None/NaN/'nan'
    become the empty string; everything else stays verbatim."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    sv = str(value)
    return "" if sv.strip().lower() == "nan" else sv


def _category_issue(cat: str, sub: str, taxonomy: dict) -> str | None:
    """Legacy category validation: strict when the
    pair is under the current taxonomy, forgiving for legacy category names,
    rejecting only real errors (empty category / unknown subcategory)."""
    if not cat:
        return "category is empty"
    if cat in taxonomy and (not sub or sub in taxonomy[cat]):
        return None
    from domain.validation import validate_category_subcategory
    try:
        validate_category_subcategory(cat, sub)
    except ValueError as e:
        from domain.taxonomy import CATEGORIES as _CATS
        if cat in _CATS and sub and sub not in _CATS.get(cat, []):
            return str(e)
        if (cat not in _CATS and sub
                and sub not in [s for vals in _CATS.values() for s in vals]):
            if ("Food & Dining" not in cat and "Housing" != cat
                    and "Personal" != cat):
                return str(e)
    return None


def _prepare_row(raw: dict, statement_currency: str | None, rates,
                 taxonomy: dict):
    """Validate one reviewed row; returns (prepared_dict, issue_or_None).
    ``rates`` gives the rates of a day (_rates_by_day).

    Mirrors legacy _save_edited_row: first failing
    check wins, amount_eur is always recomputed here (never trusted)."""
    get = raw.get if isinstance(raw, dict) else (lambda k, d=None: getattr(raw, k, d))

    try:
        row_amount = float(get("amount"))
        if math.isnan(row_amount):
            raise TypeError("nan amount")
    except (TypeError, ValueError):
        return None, "amount must be a number"
    if not (row_amount > 0):
        return None, "amount must be positive"

    cur_raw = get("currency")
    if cur_raw is None or (isinstance(cur_raw, float) and math.isnan(cur_raw)) \
            or not str(cur_raw).strip():
        row_currency = (statement_currency or "EUR")
    else:
        row_currency = str(cur_raw).strip().upper()

    cat = str(get("category") or "").strip()
    sub = str(get("subcategory") or "").strip()
    issue = _category_issue(cat, sub, taxonomy)
    if issue:
        return None, issue

    desc = _clean_nan_text(get("description"))
    if not desc.strip():
        return None, "description is empty"

    d = _as_date(get("date"))
    if d is None:
        return None, "date is missing or invalid"

    ae = _to_eur_amount(row_amount, row_currency, rates(d))
    if math.isnan(ae):
        return None, f"no exchange rate for {row_currency}"
    if not (ae > 0):
        return None, "amount converts to a non-positive EUR value"
    from domain.money import MAX_AMOUNT
    if ae > MAX_AMOUNT:
        return None, "amount exceeds the EUR limit"

    return {"date": d, "description": desc, "amount": row_amount,
            "currency": row_currency, "category": cat, "subcategory": sub,
            "amount_eur": ae}, None


def _suggestion_dict(cat, sub, cat_conf, sub_conf) -> dict:
    """One suggestion record with legacy source/confidence rules."""
    import forecasting as _forecasting

    sub = "" if sub in (None, "—") else str(sub).strip()
    try:
        cat_conf_v = float(cat_conf)
    except (TypeError, ValueError):
        cat_conf_v = 0.0
    if cat_conf_v >= _forecasting.CATEGORY_CONFIDENCE:
        source = "classifier"
        confidence = round(cat_conf_v, 4)
        if sub:
            try:
                sub_conf_v = float(sub_conf)
            except (TypeError, ValueError):
                sub_conf_v = 0.0
            if sub_conf_v >= _forecasting.SUBCATEGORY_CONFIDENCE:
                sub_source, sub_confidence = "classifier", round(sub_conf_v, 4)
            else:  # keyword refinement
                sub_source, sub_confidence = "keywords", None
        else:
            sub_source, sub_confidence = None, None
    else:
        source, confidence = "keywords", None
        sub_source, sub_confidence = "keywords", None
    model_version = (int(_forecasting.CATEGORIZER_MODEL_VERSION)
                     if source == "classifier" else None)
    return {"source": source, "category": str(cat or ""),
            "subcategory": sub, "confidence": confidence,
            "subcategory_source": sub_source,
            "subcategory_confidence": sub_confidence,
            "model_version": model_version}


def _suggest_rows(descriptions, user_exp, user_id: int) -> list[dict]:
    """Suggest (category, subcategory) per description via the classifier with
    the keyword map as fallback: any classifier failure degrades to it."""
    out = []
    for desc in descriptions:
        try:
            import forecasting as _forecasting
            cat, sub, cat_conf, sub_conf = \
                _forecasting.suggest_category_and_subcategory(
                    user_exp, str(desc), user_id=int(user_id))
        except Exception:
            cat, sub, cat_conf, sub_conf = (*categorize_expense(str(desc)), 0.0, 0.0)
        out.append(_suggestion_dict(cat, sub, cat_conf, sub_conf))
    return out


def suggest_category(user_id: int, description: str) -> dict:
    """One-call categorization suggestion for the desktop API (wraps
    forecasting.suggest_category_and_subcategory with the keyword fallback)."""
    desc = str(description or "").strip()
    if not desc:
        raise ImportCommandError({
            "code": "SUGGEST_DESCRIPTION_REQUIRED",
            "message": "description must not be empty", "details": None})
    import db as db_module
    user_exp = db_module.get_expenses(int(user_id))
    suggestion = _suggest_rows([desc], user_exp, user_id)[0]
    return {"description": desc, **suggestion}


# ── Statement parsing (preview) ────────────

def _read_csv_dataframe(content: bytes):
    """Delimiter-sniffing CSV reader. Every cell stays text, because pandas
    would read the thousands in "2.350" as 2.35 (NJO-145)."""
    import pandas as pd
    sniff_sep = ","
    try:
        sample = content[:4096].decode("utf-8", errors="ignore")
        if sample:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            sniff_sep = dialect.delimiter
    except Exception:
        sniff_sep = ","
    try:
        if sniff_sep == ";":
            return pd.read_csv(io.BytesIO(content), sep=";", engine="python", dtype=str)
        if sniff_sep == "\t":
            return pd.read_csv(io.BytesIO(content), sep="\t", engine="python", dtype=str)
        try:
            return pd.read_csv(io.BytesIO(content), sep=None, engine="python", dtype=str)
        except Exception:
            return pd.read_csv(io.BytesIO(content), dtype=str)
    except ImportCommandError:
        raise
    except Exception as e:
        raise ImportFileInvalid({
            "code": "IMPORT_FILE_INVALID", "message": f"Could not read the file: {e}",
            "details": None}) from e


def _parse_statement(user_id: int, filename: str, content: bytes,
                     statement_currency, invert_sign: bool) -> dict:
    """Parse an uploaded statement into the review pipeline. Pure: no writes."""
    from domain.money import MAX_AMOUNT, SUPPORTED_CURRENCIES

    name = str(filename or "").lower()
    above_amount_limit = 0
    if len(content or b"") > MAX_UPLOAD_BYTES:
        raise ImportTooLarge({
            "code": "IMPORT_TOO_LARGE",
            "message": f"File too large — limit is {MAX_UPLOAD_MB} MB.",
            "details": None})
    if name.endswith(".pdf"):
        from pdf_import import extract_transactions_from_pdf
        normalised = _sanitize_normalized_frame(
            extract_transactions_from_pdf(content or b""))
        normalised["currency"] = normalised.attrs.get("statement_currency") or ""
        normalised.attrs["currency_source"] = "text"
        bank_fmt = "pdf"
        if normalised is None or normalised.empty:
            raise ImportFileInvalid({
                "code": "IMPORT_FILE_INVALID",
                "message": "Couldn't find transactions in this PDF. Check the "
                           "statement layout or export a CSV instead.",
                "details": None})
        # Sync and expense entry cap the original amount as well as its EUR
        # value. The EUR limit is checked independently during row preparation.
        above_amount_limit = int(normalised["amount"].abs().gt(MAX_AMOUNT).sum())
    elif name.endswith((".csv", ".txt")):
        raw = _read_csv_dataframe(content or b"")
        bank_fmt = detect_bank_format(raw)
        normalised = normalize_bank_csv(raw, bank_fmt)
        if normalised is None or normalised.empty:
            raise ImportFileInvalid({
                "code": "IMPORT_FILE_INVALID",
                "message": "No valid rows found. Please check the file format.",
                "details": None})
    else:
        raise ImportUnsupportedType({
            "code": "IMPORT_UNSUPPORTED_TYPE",
            "message": "Unsupported statement type — upload a CSV or PDF export.",
            "details": None})

    # Debit selection with the legacy invert toggle. The other rows are
    # incoming payments, which are only counted.
    sign_known = invert_sign or normalised.attrs.get("sign_known", False)
    negative = normalised[normalised["amount"] < 0]
    positive = normalised[normalised["amount"] > 0]
    expenses_only, incoming = (positive, negative) if invert_sign else (negative, positive)
    if expenses_only.empty and not sign_known:
        # Unsigned expenses can appear alongside explicit PDF credit rows.
        is_credit = incoming.index.isin(normalised.attrs.get("credit_rows", ()))
        expenses_only = incoming[~is_credit]
        incoming = incoming[is_credit]
    expenses_only = expenses_only.assign(amount=expenses_only["amount"].abs())
    incoming = incoming.assign(amount=incoming["amount"].abs())
    if above_amount_limit:
        # Large debits help identify incoming rows before they are omitted.
        expenses_only = expenses_only.loc[expenses_only["amount"] <= MAX_AMOUNT]
        incoming = incoming.loc[incoming["amount"] <= MAX_AMOUNT]
    if expenses_only.empty and incoming.empty and not above_amount_limit:
        raise ImportFileInvalid({
            "code": "IMPORT_FILE_INVALID",
            "message": "No importable rows found.", "details": None})

    # A currency in a cell belongs to its row. The user's choice fills empty
    # cells and replaces a currency that was only read from the text.
    import db as db_module
    settings = db_module.get_settings(int(user_id)) or {}
    stmt_cur = str(statement_currency or "").strip().upper() or None
    currency_source = normalised.attrs["currency_source"]
    cells = {*expenses_only["currency"], *incoming["currency"]}
    codes = cells - {""}
    if stmt_cur and (currency_source == "text" or "" in cells):
        if currency_source == "text":
            expenses_only["currency"] = incoming["currency"] = stmt_cur
        currency_source = "user"
    elif stmt_cur is None:
        if len(codes) == 1 and codes <= SUPPORTED_CURRENCIES.keys():
            stmt_cur = next(iter(codes))
        else:
            if "" in cells:
                currency_source = "unknown"
            stmt_cur = settings.get("default_currency", "EUR")
            if stmt_cur not in SUPPORTED_CURRENCIES:
                stmt_cur = "EUR"
    for frame in (expenses_only, incoming):
        frame["currency"] = frame["currency"].replace("", stmt_cur)

    return {"format": bank_fmt, "frame": expenses_only, "incoming": incoming,
            "statement_currency": stmt_cur, "currency_source": currency_source,
            "invert_sign": bool(invert_sign),
            "unreadable": normalised.attrs.get("unreadable", 0),
            "above_amount_limit": above_amount_limit,
            "settings": settings}


def preview_bank_import(user_id: int, filename: str, content_bytes: bytes,
                        statement_currency=None, invert_sign: bool = False) -> dict:
    """Parse a statement and return the review payload. PURE read+parse —
    never writes (legacy preview)."""
    import db as db_module
    from domain.money import get_rates
    from services.day_rates import uses_latest_rate

    parsed = _parse_statement(user_id, filename, content_bytes,
                              statement_currency, invert_sign)
    expenses_only = parsed["frame"]
    latest = get_rates(parsed["settings"])
    rates = _rates_by_day(latest)
    no_day_rate = lru_cache(maxsize=None)(uses_latest_rate)

    user_exp = db_module.get_expenses(int(user_id))
    suggestions = _suggest_rows(list(expenses_only["description"]),
                                user_exp, user_id)

    tracked: Counter = Counter()
    if user_exp is not None and not user_exp.empty:
        tracked.update(map(_dup_key, user_exp["date"], user_exp["description"],
                           user_exp["amount"], user_exp["currency"]))

    taxonomy = db_module.known_taxonomy(user_id)
    rows: list[dict] = []
    for (idx, df_row), suggestion in zip(expenses_only.iterrows(), suggestions):
        prepared, issue = _prepare_row(
            {"date": df_row["date"], "description": df_row["description"],
             "amount": df_row["amount"], "currency": df_row["currency"],
             "category": suggestion["category"],
             "subcategory": suggestion["subcategory"]},
            parsed["statement_currency"], rates, taxonomy)
        amount_eur = None
        if prepared is not None:
            amount_eur = prepared["amount_eur"]
        elif issue and issue.startswith("amount exceeds"):
            amount_eur = round(_to_eur_amount(
                float(df_row["amount"]), df_row["currency"],
                rates(_as_date(df_row["date"]))), 4)
        issues = [issue] if issue else []
        duplicate = amount_eur is not None and _take_tracked(
            tracked, _dup_key(df_row["date"], df_row["description"],
                              df_row["amount"], df_row["currency"]))
        rows.append({
            "date": _as_date(df_row["date"]),
            "description": _clean_nan_text(df_row["description"]),
            "amount": float(df_row["amount"]),
            "currency": str(df_row["currency"]),
            "amount_eur": amount_eur,
            "latest_rate": prepared is not None and no_day_rate(
                prepared["currency"], prepared["date"]),
            "category": suggestion["category"],
            "subcategory": suggestion["subcategory"],
            "suggestion": suggestion,
            "duplicate": duplicate,
            "issues": issues,
        })

    total = len(rows)
    invalid = sum(1 for r in rows if r["issues"])
    duplicate_count = sum(1 for r in rows if r["duplicate"] and not r["issues"])
    unknown_currencies = sorted({
        str(r["currency"]).strip().upper() for r in rows
        if str(r["currency"]).strip()
        and str(r["currency"]).strip().upper() != "EUR"
        and str(r["currency"]).strip().upper() not in latest})
    incoming = parsed["incoming"]
    return {
        "format": parsed["format"],
        "statement_currency": parsed["statement_currency"],
        "currency_source": parsed["currency_source"],
        "invert_sign": parsed["invert_sign"],
        "unknown_currencies": unknown_currencies,
        "rows": rows,
        "incoming_totals": [
            {"currency": str(currency), "amount": round(float(amount), 2)}
            for currency, amount in incoming.groupby("currency")["amount"].sum().items()],
        "counts": {"total": total, "importable": total - invalid - duplicate_count,
                   "duplicate": duplicate_count, "invalid": invalid,
                   "unreadable": parsed["unreadable"], "incoming": len(incoming),
                   "above_amount_limit": parsed["above_amount_limit"]},
    }


# ── Apply (service-owned batch write) ─────────────────────────────────────────

def _session():
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def _conflict_error(exc: Exception) -> Exception:
    """Key reuse maps to the shared commands.IdempotencyConflict (the wire
    contract the import routes already speak)."""
    from services.commands import IdempotencyConflict
    return IdempotencyConflict(str(exc))


_ENGINE_ERRORS = ErrorMap(
    on_conflict=_conflict_error,
    on_invalid=lambda exc: ImportCommandError({
        "code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc),
        "details": None}),
    on_unknown=lambda exc: ImportIdempotencyUnknownOutcome({
        "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
        "message": "The outcome of a previous attempt with this Idempotency-Key "
                   "is unknown — check your expenses, then import again.",
        "details": None}))


def _engine() -> IdempotencyEngine:
    """CALLER_TXN engine: one transaction covers claim + rows + bump +
    response-cache, so a failure rolls the claim back with the batch —
    nothing to release (NEVER_RELEASE_ON_UNKNOWN)."""
    return IdempotencyEngine(
        operation=IMPORT_OPERATION, errors=_ENGINE_ERRORS,
        mode=ClaimMode.CALLER_TXN,
        release_policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)


def _request_hash(payload: dict) -> str:
    """Stable hash over the logical request payload (canonical JSON) — the
    shared services.idempotency.canonical_request_hash with the json-default
    allow_nan (the former dashboard_commands mirror)."""
    return canonical_request_hash(payload)


def _normalize_apply_row(raw, statement_currency) -> dict:
    get = raw.get if isinstance(raw, dict) else (lambda k, d=None: getattr(raw, k, d))
    return {
        "date": get("date"),
        "description": _clean_nan_text(get("description")),
        "amount": get("amount"),
        "currency": get("currency"),
        "category": str(get("category") or "").strip(),
        "subcategory": str(get("subcategory") or "").strip(),
        "statement_currency": (str(statement_currency).strip().upper()
                               if statement_currency else None),
    }


def _telemetry_write_row(prepared: dict, suggestion: dict) -> dict:
    """Build the persisted row incl. suggest_* telemetry."""
    desc = prepared["description"]
    from domain.merchant import normalize_merchant
    final_cat = prepared["category"]
    final_sub = prepared["subcategory"] or ""
    suggested_cat = suggestion["category"] if suggestion else None
    accepted = None
    if suggested_cat is not None:
        accepted = bool(str(suggested_cat) == str(final_cat))
    sub_suggested = (suggestion["subcategory"] or None) if suggestion else None
    sub_accepted = None
    if sub_suggested is not None:
        sub_accepted = bool(sub_suggested == final_sub)
    return {
        "date": prepared["date"], "category": final_cat,
        "subcategory": final_sub, "description": desc,
        "amount": prepared["amount"], "currency": prepared["currency"],
        "amount_eur": prepared["amount_eur"], "recurring": False,
        "notes": "Imported from bank statement",
        "suggest_source": suggestion["source"] if suggestion else None,
        "suggest_category": suggested_cat,
        "suggest_confidence": suggestion["confidence"] if suggestion else None,
        "suggest_model_version": (suggestion["model_version"] if suggestion else None),
        "suggest_merchant": normalize_merchant(desc),
        "suggest_accepted": accepted,
        "suggest_subcategory": sub_suggested,
        "suggest_subcategory_confidence": (
            suggestion["subcategory_confidence"] if suggestion else None),
        "suggest_subcategory_source": (
            suggestion["subcategory_source"] if suggestion else None),
        "suggest_subcategory_accepted": sub_accepted,
    }


def apply_bank_import(user_id: int, rows, idempotency_key=None,
                      statement_currency=None, skipped_duplicates=None) -> dict:
    """Import reviewed rows: one transaction, claim-first durable idempotency,
    audit CREATE per row, ONE revision bump when anything was imported.

    Per-row independence (legacy semantics): a row
    that fails revalidation is counted in skipped_invalid/skipped_duplicate
    and the loop continues; a row that raises during its write is counted in
    ``failed`` and rolled back to its SAVEPOINT only — the batch is NOT
    rolled back. amount_eur is recomputed server-side (never trusted from the
    client) and every duplicate key is re-checked against the ledger.
    ``skipped_duplicates`` are the file rows that the preview marked as
    duplicates and the user left out: each uses up one tracked expense, so an
    equal row that the preview offered is still imported. With an
    Idempotency-Key an exact retry replays the stored response; key reuse
    with a different payload raises commands.IdempotencyConflict.

    5E-0 decision — NOT migrated onto idempotency.run_idempotent: that
    scaffold is the SEPARATE_TXN lifecycle; this command is CALLER_TXN
    (claim on the command's own session via claim_on_session, response
    attached to the marker pre-commit, commit/rollback IS the arbitration —
    nothing to release) with a richer cached payload than the shared outcome
    shape and post-commit ML feedback after the session closes. Same
    rationale as dashboard_commands._claim.
    """
    from db import (Expense, _add_expense_in_session, get_engine,
                    get_settings, log_audit)
    from domain.money import get_rates
    from services.day_rates import uses_latest_rate
    from sqlalchemy.orm import sessionmaker

    clean_rows = [_normalize_apply_row(r, statement_currency) for r in (rows or [])]
    skipped = list(skipped_duplicates or [])
    request_hash = _request_hash({"rows": clean_rows,
                                  "statement_currency": statement_currency,
                                  "skipped_duplicates": skipped})
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        marker, replay = _engine().claim_on_session(
            session, int(user_id), idempotency_key, request_hash)
        if replay is not None:
            if not (isinstance(replay, dict)
                    and {"changed", "summary"} <= replay.keys()):
                raise _ENGINE_ERRORS.on_unknown(replay)
            return dict(replay)

        import db as db_module
        rates = _rates_by_day(get_rates(get_settings(int(user_id)) or {}))
        no_day_rate = lru_cache(maxsize=None)(uses_latest_rate)
        stmt_cur = (str(statement_currency).strip().upper() or None) \
            if statement_currency else None

        taxonomy = db_module.known_taxonomy(int(user_id), session)
        prepared_rows: list[tuple[dict, str | None]] = [
            _prepare_row(row, stmt_cur, rates, taxonomy) for row in clean_rows]
        candidates = [prepared for prepared, issue in prepared_rows
                      if issue is None]
        # API clients cannot supply trusted suggestions or exchange rates.
        suggestions = _suggest_rows([c["description"] for c in candidates],
                                    db_module.get_expenses(int(user_id)),
                                    user_id)

        # SQLite's legacy transaction mode does not begin on SELECT. Without
        # a claim write, releasing the first row savepoint could commit it
        # before the revision bump. Serialize the duplicate check and writes.
        connection = session.connection()
        if (connection.dialect.name == "sqlite"
                and not connection.connection.driver_connection.in_transaction):
            connection.exec_driver_sql("BEGIN IMMEDIATE")

        tracked = Counter(
            _dup_key(*expense) for expense in session.query(
                Expense.date, Expense.description, Expense.amount,
                Expense.currency).filter(
                Expense.user_id == int(user_id),
                Expense.is_deleted.isnot(True)))
        for row in skipped:
            _take_tracked(tracked, _dup_key(row["date"], row["description"],
                                            row["amount"], row["currency"]))

        imported = 0
        with_latest_rate = 0
        skipped_duplicate = 0
        skipped_invalid = sum(1 for _, issue in prepared_rows if issue is not None)
        failed = 0
        affected: list[str] = []
        feedback_events: list[dict] = []

        for prepared, suggestion in zip(candidates, suggestions):
            if _take_tracked(tracked, _dup_key(
                    prepared["date"], prepared["description"],
                    prepared["amount"], prepared["currency"])):
                skipped_duplicate += 1
                continue
            write_row = _telemetry_write_row(prepared, suggestion)
            try:
                # SAVEPOINT per row: a poisoned row rolls back alone while the
                # already-imported rows of this batch stay intact.
                with session.begin_nested():
                    obj = _add_expense_in_session(session, int(user_id), write_row)
                    log_audit(session, int(user_id), "CREATE", "expenses",
                              obj.id, write_row)
            except Exception:
                failed += 1
                continue
            imported += 1
            with_latest_rate += no_day_rate(prepared["currency"], prepared["date"])
            affected.append(str(obj.id))
            if write_row.get("suggest_source") and write_row.get("suggest_category"):
                feedback_events.append({
                    "expense_id": str(obj.id),
                    "raw_description": write_row["description"],
                    "merchant_canonical": write_row["suggest_merchant"],
                    "predicted_category": write_row["suggest_category"],
                    "predicted_confidence": write_row["suggest_confidence"],
                    "selected_category": write_row["category"],
                    "model_version": write_row["suggest_model_version"],
                })

        revision = None
        if imported:
            revision = int(db_module.bump_data_revision(int(user_id),
                                                        session=session))
        response = {
            "changed": imported > 0,
            "revision": revision,
            "affected_ids": affected[:10],
            "message": (f"Successfully imported {imported} expenses."
                        + (f" {with_latest_rate} of them use the latest exchange "
                           "rate, because there is no rate for their day."
                           if with_latest_rate else "")
                        if imported else
                        f"No expenses could be imported "
                        f"({skipped_duplicate + skipped_invalid} skipped, "
                        f"{failed} failed)."),
            "summary": {"imported": imported,
                        "skipped_duplicate": skipped_duplicate,
                        "skipped_invalid": skipped_invalid,
                        "failed": failed},
        }
        store_result_on_marker(marker, response)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    # Post-commit ML feedback, matching legacy db.add_expense (db.py:1997-2005).
    for event in feedback_events:
        try:
            import db as db_module
            db_module.record_ml_feedback(int(user_id), event)
        except Exception:
            pass
    return response
