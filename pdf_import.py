"""
pdf_import.py — Bank statement PDF parsing (generic, review-first).

Most consumer banks export statements as PDFs. We extract tables where the
PDF has them (trying a "lines" strategy first, then a more tolerant "text"
strategy for borderless PDFs), otherwise parse text lines with date/amount
patterns. Output is always the same normalized frame the CSV importer produces,
and every row still passes through the human review editor before anything is
saved.

Parsing helpers are pure functions (unit-tested with mocked pdfplumber output).
"""

import io
import math
import re
import unicodedata
from collections import Counter
from datetime import datetime
from typing import NamedTuple

import pandas as pd
import pdfplumber

from domain.money import MAX_AMOUNT

# --- Date patterns -----------------------------------------------------------
# Ambiguous dd.mm.yyyy / mm.dd.yyyy / dd-mm-yyyy (day-first by default;
# day>12 heuristic). ISO/yyyy-first formats are matched FIRST above.
_DATE_AMBIG_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")
# ISO / yyyy.mm.dd / yyyy/mm/dd / yyyy-mm-dd.
_DATE_ISO_RE = re.compile(r"\b(\d{4})[-./](\d{1,2})[-./](\d{1,2})\b")
_DATE_RES = [_DATE_AMBIG_RE, _DATE_ISO_RE]

# --- Amount pattern ----------------------------------------------------------
# Digits with optional '.'/',' groups of 1-3 digits, bounded so it does not
# swallow neighbouring digits (dates are stripped before amounts anyway).
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])([-+]?)(\d+(?:[.,]\d{1,3})*)(?![\d.,])"
)

# "2 350,40", with an optional sign, bracket or currency symbol in front. In text
# lines, "2" can also be a shop number; see _join_space_thousands.
_SPACE_THOUSANDS_RE = re.compile(
    r"(?<!\S)([-+\u2212\u2013(€$£]*)([1-9]\d{0,2}(?:\s\d{3})+([.,])\d{1,2})(?![\d.,])"
)
# The same in a table cell, which holds one number, so "2" cannot be a shop number.
# Whole numbers must be on one line: "100" above "200" is two numbers. The first
# part is the space in "- 20,00", which would lose the minus.
_CELL_SPACE_THOUSANDS_RE = re.compile(
    r"^[-+]\s+(?=\d)|"
    r"(?<![\d.,])[1-9]\d{0,2}(?:(?:\s\d{3})+[.,]\d{1,2}|(?:[^\S\r\n]\d{3})+)(?![\d.,])"
)
# "2.350,40", "2,350.40" and "2350,40": thousands written without a space.
_OTHER_THOUSANDS_RE = re.compile(
    r"(?<![\d.,])(?:\d{1,3}(?:[.,]\d{3})+|\d{4,})[.,]\d{1,2}(?![\d.,])"
)

# Currency symbols stripped before amount parsing.
_CURRENCY_SYMBOLS = "€$£¥₣₹₽₺₴₩₪₫₱₦﷼\u20ac\u20bd\u20a4\u20b9\u20ba"
# Currency codes optionally appended/prepended to amounts (e.g. "1.234,56 EUR", "RSD 123").
_CURRENCY_CODES_RE = re.compile(r"^(?:EUR|RSD|USD|GBP|CHF|HRK|BAM|HUF|RON|BGN|PLN|CZK)\b|\b(?:EUR|RSD|USD|GBP|CHF|HRK|BAM|HUF|RON|BGN|PLN|CZK)$", re.IGNORECASE)
# A code can also touch a bracket or a minus: "20,00-RSD", "RSD(20,00)".
_CURRENCY_CODE_STRIP_RE = re.compile(r"^\s*(?:EUR|RSD|USD|GBP|CHF|HRK|BAM|HUF|RON|BGN|PLN|CZK)(?:\s+|(?=\())|(?:\s+|(?<=[-)]))(?:EUR|RSD|USD|GBP|CHF|HRK|BAM|HUF|RON|BGN|PLN|CZK)\s*$", re.IGNORECASE)

# --- Column-role vocabulary --------------------------------------------------
_BALANCE_WORDS = re.compile(
    r"balan|saldo|stanje|sold|solda|available|verfügbar|bilan|solde|kontostand|салдо",
    re.IGNORECASE,
)
_DEBIT_WORDS = re.compile(
    r"debit|soll|belast|zadužen|zaduzen|terećen|terecen|duguje|должи|\bout\b|withdrawal",
    re.IGNORECASE,
)
_CREDIT_WORDS = re.compile(
    r"credit|haben|gutschrift|prihod|potraž|potraz|potražuje|potrazuje|побарува|\bin\b|deposit",
    re.IGNORECASE,
)
_DATE_WORDS = re.compile(
    r"\bdate\b|datum|датум|dátum|booked|posting",
    re.IGNORECASE,
)
_AMOUNT_WORDS = re.compile(
    r"\bamount\b|iznos|износ|betrag|montant|importe|summe|promet|промет",
    re.IGNORECASE,
)
# "Poziv na broj (zaduženje)" is a reference number, not a debit amount.
_REFERENCE_WORDS = re.compile(
    r"\bbroj\b|\bnumber\b|nummer|\bref\b|referen|šifra|sifra",
    re.IGNORECASE,
)
_DESC_WORDS = re.compile(
    r"description|opis|опис|details|narrative|transaction|svrha|namena|намена",
    re.IGNORECASE,
)

# Header vocabulary (used to keep header words out of descriptions).
_HEADER_WORDS = {
    "date", "description", "debit", "credit", "amount", "balance",
    "details", "value", "iznos", "opis", "datum",
    # Serbian
    "duguje", "potražuje", "potrazuje", "saldo", "promet", "stanje", "prenos",
    "zaduženje", "zaduzenje", "odobrenje", "naplata", "uplata",
    # Macedonian (Cyrillic)
    "датум", "опис", "износ", "должи", "побарува", "салдо", "промет", "намена",
    # German
    "betrag", "buchungstag", "wertstellung", "verwendungszweck", "soll", "haben",
    "kontostand",
}

# Summary / balance / page-furniture lines to skip when they carry no date.
_NOISE_RE = re.compile(
    r"opening|closing|carried\s+forward|brought\s+forward|b/?\s?f|c/?\s?f|"
    r"\bbalance\b|saldo|stanje|prenos|starting|ending|\btotal\b|subtotal|suma|"
    r"ukupno|totaal|"
    r"page\s+\d|statement\s+period|account\s+number|\biban\b|sort\s+code|"
    r"\bswift\b|\bbic\b|www\.|\btel\b|\bvat\b|tax\s+id",
    re.IGNORECASE,
)

# --- Statement currency (NJO-194) ---------------------------------------------
# Lines that can name the currency of the statement: a label, the title and the
# headers of the money columns.
_CURRENCY_LINE_RE = re.compile(
    r"valut|валут|currency|währung|waehrung|moneta|"
    r"izvod|извод|statement|kontoauszug|ra[čc]un|рачун|\baccount\b|\bkonto\b|"
    r"\bamount\b|iznos|износ|betrag|isplat|исплат|uplat|уплат|debit|credit|"
    r"\bsoll\b|\bhaben\b|duguje|дугује|potraž|potraz|потраж|zaduž|zaduz|задуж|"
    r"odobren|одобрењ|promet|промет|balance|saldo|салдо|stanje|стање",
    re.IGNORECASE,
)
# The currency of a purchase abroad, and the name of the account holder ("RON").
_NOT_CURRENCY_LINE_RE = re.compile(
    r"\borig|foreign|holder|inhaber|vlasni|власни|\bname\b|naziv|назив",
    re.IGNORECASE,
)
_DINAR_RE = re.compile(r"\b(?:dinar\w*|динар\w*|рсд|дин)\b", re.IGNORECASE)
# "50.000 EUR" and "EUR 20,00" are amounts, which can have another currency. The
# end of an account number ("160-123-45 RSD") is not an amount.
_TAGGED_AMOUNT_RE = re.compile(
    r"(?<![\d.,/-])\d{1,3}(?:[.,\s]?\d{3})*(?:[.,]\d{1,2})?\s?(?:[A-Z]{3}\b|din\b|[€$])|"
    r"(?:\b[A-Z]{3}|[€$])\s?\d+(?:[.,]\d+)+",
    re.IGNORECASE,
)

# Table extraction settings: "lines" first, tolerant "text" fallback for
# borderless PDFs.
_TABLE_SETTINGS = [
    {"vertical_strategy": "lines", "horizontal_strategy": "lines"},
    {
        "vertical_strategy": "text",
        "horizontal_strategy": "text",
        "snap_tolerance": 4,
        "join_tolerance": 4,
        "text_x_tolerance": 3,
        "text_y_tolerance": 3,
    },
]


def _parse_date_token(tok: str):
    """Parse a date token; returns datetime.date or None.

    Supports dd.mm.yyyy / mm.dd.yyyy (day-first by default, with a day>12
    heuristic for ambiguity) and yyyy-mm-dd / yyyy.mm.dd / yyyy/mm/dd.
    """
    if tok is None:
        return None
    s = str(tok).strip()
    # ISO / yyyy-first dates.
    m = _DATE_ISO_RE.search(s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        except ValueError:
            pass
    # Ambiguous dd/mm vs mm/dd.
    m = _DATE_AMBIG_RE.search(s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            # 2-digit years: 00-50 -> 2000s, 51-99 -> 1900s.
            y = y + (2000 if y <= 50 else 1900)
        if a > 12 and b <= 12:
            d, mo = a, b          # first token is the day (dd/mm)
        elif b > 12 and a <= 12:
            mo, d = a, b          # second token is the day (mm/dd)
        else:
            d, mo = a, b          # default: day-first
        try:
            return datetime(y, mo, d).date()
        except ValueError:
            return None
    return None


def _parse_amount_core(raw: str):
    """Convert a sign-less numeric string (digits, '.', ',') to a float.

    Handles integers, Serbian thousands "1.200" (3-digit dot groups), and the
    decimal forms "1.234,56" / "1,234.56" / "1234,56" / "1200.00".
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    has_dot = "." in raw
    has_comma = "," in raw
    if has_dot and has_comma:
        # The last separator is the decimal separator.
        if raw.rfind(".") > raw.rfind(","):
            dec, thousands = ".", ","
        else:
            dec, thousands = ",", "."
        intpart, _, frac = raw.rpartition(dec)
        intpart = intpart.replace(thousands, "")
        frac = frac.replace(thousands, "")
    elif has_dot:
        groups = raw.split(".")
        if all(len(g) == 3 for g in groups[1:]):
            # Thousands separator (Serbian "1.200").
            intpart, frac = "".join(groups), ""
        else:
            intpart, _, frac = raw.rpartition(".")
            intpart = intpart.replace(".", "")
    elif has_comma:
        groups = raw.split(",")
        if all(len(g) == 3 for g in groups[1:]):
            # Thousands separator ("1,200").
            intpart, frac = "".join(groups), ""
        else:
            intpart, _, frac = raw.rpartition(",")
            intpart = intpart.replace(",", "")
    else:
        intpart, frac = raw, ""
    intpart = intpart or "0"
    try:
        if frac:
            return float(f"{intpart}.{frac}")
        return float(intpart)
    except ValueError:
        return None


def _strip_sign_and_currency(s: str) -> tuple[float, str]:
    """Take brackets, a minus at the end and the currency off a number.

    Returns (-1.0 or 1.0, the rest). They are removed in any order, so that
    "20,00- RSD" and "RSD (20,00)" keep their minus (NJO-152). A sign in front
    stays in the rest."""
    # Normalise typographic minus and non-breaking spaces.
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u00a0", " ").strip()
    sign = 1.0
    prev = None
    while prev != s:
        prev = s
        s = _CURRENCY_CODE_STRIP_RE.sub("", s).strip()
        s = s.strip(_CURRENCY_SYMBOLS + " \t")
        if s.startswith(("-", "+")):
            s = s[0] + s[1:].lstrip(_CURRENCY_SYMBOLS + " \t")
        # Parenthesised negative: (45.00) -> -45.00.
        if s.startswith("(") and s.endswith(")"):
            sign *= -1.0
            s = s[1:-1].strip()
        # Trailing minus (accounting style): 45.00- -> -45.00.
        if s.endswith("-"):
            sign *= -1.0
            s = s[:-1].strip()
    return sign, s


def _parse_amount_token(tok: str) -> float | None:
    """Parse one amount token to a float, or None.

    Accepts integers ("1200"), Serbian thousands ("1.200"), decimal forms
    ("1.234,56" / "1,234.56"), a space for thousands ("1 234,56"),
    parenthesised negatives ("(45.00)") and currency symbols. Dates are recognised
    and never parsed as amounts.
    """
    if tok is None:
        return None
    s = str(tok).strip()
    if not s:
        return None
    sign, s = _strip_sign_and_currency(s)
    # A whole ISO date (e.g. "2025-01-02") is not an amount, even though its
    # year part matches the number pattern.
    if _DATE_ISO_RE.fullmatch(s):
        return None
    s = _CELL_SPACE_THOUSANDS_RE.sub(lambda m: "".join(m[0].split()), s)
    m = _AMOUNT_RE.search(s)
    if not m:
        return None
    # A date-like match is not an amount.
    if _parse_date_token(m.group(0)) is not None:
        return None
    if m.group(1) == "-":
        sign *= -1.0
    val = _parse_amount_core(m.group(2))
    if val is None:
        return None
    return sign * val


def _is_pure_amount_cell(cell: str) -> bool:
    """True when a whole cell is nothing but a (possibly signed/parenthesised,
    possibly currency-prefixed) number — used for headerless tables where
    description cells may contain digits (e.g. 'PAYMENT REF 1234').

    Strips both currency symbols (€/$/...) and currency codes (EUR/RSD/...) on
    either end so headerless amounts like "1.234,56 EUR" or "RSD 1.234,56"
    are recognised (previously returned 0 rows). Per-value thousands heuristic
    is handled by _parse_amount_core, not here.

    With a space for thousands, decimals or a sign in front are needed: "2 350,40"
    is an amount, "123 456" can be a reference number."""
    _, s = _strip_sign_and_currency(str(cell or ""))
    if not s or _DATE_ISO_RE.fullmatch(s):
        return False
    if _parse_date_token(s) is not None:
        return False
    if re.search(r"^[-+]|[.,]\d{1,2}$", s):
        s = _CELL_SPACE_THOUSANDS_RE.sub(lambda m: "".join(m[0].split()), s)
    return bool(_AMOUNT_RE.fullmatch(s))


def _number_style(cell: str) -> int:
    """How much a number cell is written like money: 2 with decimals, a sign or a
    currency, 1 with only a thousands separator, 0 for a plain whole number."""
    cell = str(cell).replace("\u00a0", " ").strip()
    _, s = _strip_sign_and_currency(cell)
    if s != cell or re.search(r"^[-+]|[.,]\d{1,2}$", s):
        return 2
    return 1 if "." in s or "," in s else 0


def _is_noise(s: str) -> bool:
    return bool(_NOISE_RE.search(s or ""))


def _is_real_amount_token(tok: str) -> bool:
    """True when a bare number token looks like a genuine transaction amount.
    A lone page number such as '2' is NOT a real amount (it would complete a
    pending transaction with amount=2.0 and orphan the real amount on the next
    line). Require a decimal separator OR at least three digits to qualify.
    Parenthesised/trailing-minus/currency prefixes are counted as amount-like
    regardless, since '(2)' is not a realistic page reference.
    """
    if tok is None:
        return False
    s = str(tok).strip()
    if not s:
        return False
    # Parenthesised negatives and trailing-minus accounting forms are amounts.
    has_paren = s.startswith("(") and s.endswith(")")
    has_trailing_minus = s.endswith("-")
    if has_paren:
        s = s[1:-1].strip()
    if has_trailing_minus:
        s = s[:-1].strip()
    # Strip currency symbols/codes that do not affect the digit count.
    s = _CURRENCY_CODE_STRIP_RE.sub("", s).strip()
    s = s.strip(_CURRENCY_SYMBOLS + " \t")
    # Anything with a decimal separator (dot or comma) qualifies.
    if "." in s or "," in s:
        return True
    # Otherwise require three or more digits (rejects page numbers like '2').
    digits = sum(ch.isdigit() for ch in s)
    return digits >= 3


def _money_tokens(amts):
    """Pick the tokens of a dated line that are written like money, so that a
    shop or branch number is not taken as the amount. In order of preference:
    decimals or a leading minus, then a thousands separator. Returns [] when
    the line has only plain whole numbers."""
    # "12.50EUR" is written like money, "V2.0" is not.
    pure = [(t, a) for t, a in amts
            if _is_pure_amount_cell(re.sub(r"^[A-Za-z]{3}|[A-Za-z]{3}$", "", t))]
    return ([(t, a) for t, a in pure
             if re.search(r"[.,]\d{1,2}\D*$", t) or t[0] in "-\u2212"]
            or [(t, a) for t, a in pure if "." in t or "," in t])


def _is_monotonic(vals) -> bool:
    if len(vals) < 2:
        return False
    n = len(vals) - 1
    inc = sum(1 for a, b in zip(vals, vals[1:]) if b >= a)
    dec = sum(1 for a, b in zip(vals, vals[1:]) if b <= a)
    return max(inc, dec) >= 0.8 * n


def _classify_columns(rows) -> dict:
    """Classify columns by header words found in the rows before the first
    dated (data) row. Returns {column_index: role} where role is one of
    'date', 'description', 'debit', 'credit', 'amount', 'balance'."""
    if not rows:
        return {}
    rows = [list(r) for r in rows if r]
    if not rows:
        return {}
    n_cols = max(len(r) for r in rows)
    header_rows = []
    for r in rows:
        cells = [str(c or "").strip() for c in r]
        if any(_parse_date_token(c) is not None for c in cells):
            break
        header_rows.append(r)
    roles = {}
    for col in range(n_cols):
        texts = [str(r[col] or "").strip() for r in header_rows if col < len(r)]
        joined = " ".join(texts)
        if not joined.strip():
            continue
        j = joined.lower()
        money = " ".join(t for t in texts if not _REFERENCE_WORDS.search(t))
        if _BALANCE_WORDS.search(j):
            roles[col] = "balance"
        elif _DEBIT_WORDS.search(money) or j.strip() in ("isplata", "isplate"):
            roles[col] = "debit"
        elif _CREDIT_WORDS.search(money) or j.strip() in ("uplata", "uplate"):
            roles[col] = "credit"
        elif _DATE_WORDS.search(j):
            roles[col] = "date"
        elif _AMOUNT_WORDS.search(money):
            roles[col] = "amount"
        elif _DESC_WORDS.search(j):
            roles[col] = "description"
    return roles


def _detect_balance_column(rows, roles):
    """Return the index of the running balance column when no header names it,
    or None. ``roles`` are the known headers; a column with one is never the balance.

    The balance is the column whose step from row to row is the amount in another
    column. Without such a column, it is the last of two or more numeric columns,
    when its values only rise or only fall and it has a value next to another
    amount (a credit column has none). Columns written less like money, such as
    reference numbers, do not count there."""
    data_rows = [
        r for r in rows
        if any(_parse_date_token(str(c or "").strip()) is not None for c in r)
    ]
    if len(data_rows) < 3:
        return None
    columns = {}   # column index -> its value in each dated row, or None
    styles = {}    # column index -> its highest _number_style
    for col in range(max(len(r) for r in data_rows)):
        if roles.get(col) in ("date", "description"):
            continue
        cells = [str(r[col] or "").strip() if col < len(r) else "" for r in data_rows]
        vals = [_parse_amount_token(c) if _is_pure_amount_cell(c) else None for c in cells]
        if any(v is not None for v in vals):
            columns[col] = vals
            styles[col] = max(_number_style(c) for c, v in zip(cells, vals) if v is not None)
    candidates = [
        col for col, vals in columns.items()
        if col not in roles and sum(v is not None for v in vals) / len(vals) >= 0.7
    ]

    best, best_share = None, 0.0
    for col in candidates:
        vals = columns[col]
        steps = [(i, round(abs(vals[i + 1] - vals[i]), 2)) for i in range(len(vals) - 1)
                 if vals[i] is not None and vals[i + 1] is not None]
        # The step belongs to the later row: the next one, or this one when the
        # newest row is first.
        for later in (1, 0):
            hits = sum(
                step != 0 and any(
                    other[i + later] is not None and round(abs(other[i + later]), 2) == step
                    for c, other in columns.items() if c != col)
                for i, step in steps)
            if steps and hits / len(steps) >= max(best_share, 0.5):
                best, best_share = col, hits / len(steps)
    if best is not None:
        return best

    money = [col for col in columns if styles[col] == max(styles.values())]
    last = max(money, default=None)
    if (last in candidates
            and any(columns[last][i] is not None and columns[c][i] is not None
                    for c in money if c != last for i in range(len(data_rows)))
            and _is_monotonic([v for v in columns[last] if v is not None])):
        return last
    return None


def _amount_columns(rows, roles, balance_col) -> list[int]:
    """The columns that can hold the amount, best first (NJO-154).

    Columns with an amount, debit or credit header, when they hold a number.
    Without them, the columns that are written most like money, so that a
    reference number is not the amount. These are also added when only one of
    debit and credit has a known header, because the other one is then unknown."""
    headed, styles = set(), {}
    for row in rows:
        cells = [str(c or "").strip() for c in row]
        if not any(_parse_date_token(c) is not None for c in cells):
            continue
        for col, cell in enumerate(cells):
            role = roles.get(col)
            if col == balance_col or _parse_date_token(cell) is not None:
                continue
            if role in ("amount", "debit", "credit") and _parse_amount_token(cell) is not None:
                headed.add(col)
            elif role is not None or not _is_pure_amount_cell(cell):
                continue
            styles[col] = max(styles.get(col, 0), _number_style(cell))
    unknown = [col for col in sorted(styles)
               if col not in headed and styles[col] == max(styles.values())]
    if not headed:
        return unknown
    names = set(roles.values())
    if "amount" in names or {"debit", "credit"} <= names:
        return sorted(headed)
    return sorted(headed) + unknown


def _join_space_thousands(pages: list[str]) -> list[str]:
    """Write "2 350,40" as "2350,40" when the statement uses a space for
    thousands (NJO-147).

    One line cannot tell "SHOP 2 350,40" (2,350.40) from "SHOP 2" with 350.40,
    so all pages are counted. A number shows the space when something in front
    of it rules out a shop number: a sign, another amount, or the title of a
    balance or total line. Without more such numbers than numbers like
    "2.350,40" or "2350,40", nothing is joined and "2" stays in the description.
    """
    spaces = others = 0
    balances = set()   # last number of each line
    for line in "\n".join(pages).splitlines():
        dated = _parse_date_token(line) is not None
        for rx in _DATE_RES:
            line = rx.sub(" ", line)
        others += len(_OTHER_THOUSANDS_RE.findall(line))
        for m in _SPACE_THOUSANDS_RE.finditer(line):
            before = line[:m.start()]
            amount = re.search(r"\d([.,])\d{1,2}[-)]?(?:\s?[A-Z]{3})?\s+$", before)
            title = not dated and _is_noise(before) and not re.search(r"\d", before)
            if m[1] or title or (amount and amount[1] == m[3]):
                spaces += 1
        balances.add(_last_number(line))
    if spaces <= others:
        return pages

    def join(m):
        number = m[2]
        balance = _last_number(m.string)
        if not m[1] and balance is not None and m.string[m.end():].strip():
            # "MAXI 123 350,40 97 649,60": use 350,40 only when it, and not
            # 123 350,40, is the step between two balances of the statement.
            groups = number.split()
            for i in range(len(groups)):
                value = _parse_amount_core("".join(groups[i:]))
                if {round(balance + value, 2), round(balance - value, 2)} & balances:
                    return " ".join(groups[:i] + ["".join(groups[i:])])
        return m[1] + "".join(number.split())

    return ["\n".join(_SPACE_THOUSANDS_RE.sub(join, line) for line in page.splitlines())
            for page in pages]


def _last_number(line: str) -> float | None:
    """The last number with decimals of a line, with spaces read as thousands."""
    line = _SPACE_THOUSANDS_RE.sub(lambda m: m[1] + "".join(m[2].split()), line)
    numbers = re.findall(r"(?<!\S)\S*\d[.,]\d{1,2}(?!\S*\d)\S*", line)
    return _parse_amount_token(numbers[-1]) if numbers else None


def _is_untagged_amount(token):
    return (_is_pure_amount_cell(token)
            and not _CURRENCY_CODES_RE.search(token)
            and not any(char in _CURRENCY_SYMBOLS for char in token))


def _foreign_amount_marker(tokens, money):
    """Locate a tagged original amount before the local amount and balance."""
    if len(money) != 3:
        return None
    original, local, balance = (token for token, _ in money)
    if not (_is_untagged_amount(local) and _is_untagged_amount(balance)):
        return None

    index = tokens.index(original)
    following = tokens[index + 1:]
    if _CURRENCY_CODES_RE.fullmatch(original[-3:]) and following[:2] == [local, balance]:
        return index
    if (len(following) >= 3 and _CURRENCY_CODES_RE.fullmatch(following[0])
            and following[1:3] == [local, balance]):
        return index + 1
    return None


def _is_standalone_currency(token):
    return bool(_CURRENCY_CODES_RE.fullmatch(token)) or not token.strip(_CURRENCY_SYMBOLS)


def _is_wrapped_amount_line(tokens):
    """Recognize an amount-only continuation, optionally with a currency code."""
    return all(
        _is_pure_amount_cell(token)
        or _is_standalone_currency(token)
        or (_CURRENCY_CODES_RE.fullmatch(token[-3:]) and _is_pure_amount_cell(token[:-3]))
        for token in tokens
    )


def _text_description(text):
    return re.sub(r"\s{2,}", " ", text).strip(" -–—|")


def parse_text_lines(text: str, join_spaces: bool = True) -> list[dict]:
    """Extract transactions from plain text lines (date ... description ... amount).

    A formatted amount on its own line takes precedence over a plain number
    on the dated line. Otherwise the dated number remains a fallback.

    With join_spaces=False the caller has already joined space-grouped amounts
    across the statement.
    """
    if join_spaces:
        text = _join_space_thousands([text or ""])[0]
    out = []
    pending_tx = None
    pending_fallback = None
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        d = _parse_date_token(s)
        # Strip dates BEFORE looking for amounts (dates must not parse as amounts).
        s2 = s
        for rx in _DATE_RES:
            s2 = rx.sub(" ", s2)
        if d is None:
            s2 = s2.replace("|", " ").replace("\u2502", " ")
            s2 = re.sub(r"(?<!\S)([-+\u2212\u2013\u2014])\s+(?=\d)", r"\1", s2)
        tokens = s2.split()
        amts = [(t, a) for t in tokens if (a := _parse_amount_token(t)) is not None]
        money = _money_tokens(amts)
        marker = _foreign_amount_marker(tokens, money)
        if d is None:
            # Keep pending transactions across page furniture such as 'Page 2 of 5'.
            if _is_noise(s):
                continue
            amount_like = any(_is_real_amount_token(t) for t, _ in amts)
            if pending_tx is not None and amts:
                amount_only = _is_wrapped_amount_line(tokens)
                formatted = bool(money) or any(
                    _number_style(t) == 2 or _is_standalone_currency(t)
                    for t in tokens
                )
                # Require stronger evidence to displace a dated amount. When
                # there is no dated amount, keep accepting existing amount
                # continuations with labels such as CR or DR.
                if (amount_only and formatted) or (pending_fallback is None and amount_like):
                    # The first monetary value wins over the trailing balance.
                    amount = money[1][1] if marker is not None else (money or amts)[0][1]
                    if amount and math.isfinite(amount):
                        out.append({**pending_tx, "amount": amount})
                    pending_tx = None
                    pending_fallback = None
                if amount_only or amount_like:
                    continue
            if amount_like:
                continue
            # Wrapped description continuation of the current transaction.
            cont = _text_description(s)
            if cont and pending_tx is not None:
                pending_tx["description"] += " " + cont
                if pending_fallback is not None:
                    pending_fallback["description"] += " " + cont
            elif cont and out:
                out[-1]["description"] += " " + cont
            continue

        if pending_fallback is not None:
            out.append(pending_fallback)
        pending_tx = None
        pending_fallback = None
        if not money:
            pending_tx = {
                "date": d,
                "description": _text_description(s2) or "Bank transaction",
                "currency": "EUR",
            }
            if not amts:
                continue

        # Without a tagged original amount, take the first monetary value.
        amount = money[1][1] if marker is not None else (money or amts)[0][1]
        if not amount or not math.isfinite(amount):
            continue
        if money:
            used = {t for t, _ in money}
            desc = " ".join(t for i, t in enumerate(tokens) if t not in used and i != marker)
        else:
            desc = _AMOUNT_RE.sub("", s2).strip()
        row = {"date": d, "description": _text_description(desc) or "Bank transaction",
               "amount": amount, "currency": "EUR"}
        if money:
            out.append(row)
        else:
            pending_fallback = row
    if pending_fallback is not None:
        out.append(pending_fallback)
    return out


class _TableTransaction(NamedTuple):
    data: dict
    is_credit: bool
    amount_cell: str


def parse_table_rows(rows) -> list[dict]:
    """Extract transactions from raw table rows (lists of cell strings)."""
    return [row.data for row in _parse_table_rows(rows)]


def _parse_table_rows(rows) -> list[_TableTransaction]:
    out = []
    if not rows:
        return out
    rows = [list(r) for r in rows]
    roles = _classify_columns(rows)
    balance_col = None if "balance" in roles.values() else _detect_balance_column(rows, roles)
    amount_cols = _amount_columns(rows, roles, balance_col)
    for row in rows:
        if not row:
            continue
        cells = [str(c or "").strip() for c in row]
        d = None
        amounts = {}  # column index -> signed amount
        desc_parts = []
        for col, cell in enumerate(cells):
            if not cell:
                continue
            role = roles.get(col)
            cell_date = _parse_date_token(cell)
            if d is None and cell_date is not None:
                d = cell_date
                continue
            # Skip balance cells (by header role or content heuristic).
            if role == "balance" or col == balance_col:
                continue
            if role == "date":
                continue
            # Amount parsing by column ROLE: description columns are never
            # amount-parsed (a description like 'PAYMENT REF 1234' must not
            # become the amount). Headerless cells count only when they are
            # pure numbers.
            a = None
            if cell_date is None and (
                    role in ("amount", "debit", "credit")
                    or (role is None and _is_pure_amount_cell(cell))):
                a = _parse_amount_token(cell)
            if a is not None and col in amount_cols:
                if role == "debit":
                    a = -abs(a)
                elif role == "credit":
                    a = abs(a)
                amounts[col] = a
                continue
            # Another number written like money, such as a rate, is left out. A
            # plain whole number, such as a reference, stays in the description.
            if a is not None and _number_style(cell) > 0:
                continue
            # Description candidate. (Row-level protection already drops
            # rows without a date/amount, so a cell-level _is_noise filter is
            # intentionally NOT applied here — _NOISE_RE matches merchant names
            # like 'TOTAL ENERGY DRINK', 'IBAN CAFE', 'VAT SOLUTIONS'.
            # _is_noise remains in use for line-level filtering in
            # parse_text_lines.)
            if (role in (None, "description")
                    and cell.lower() not in _HEADER_WORDS):
                desc_parts.append(cell)
        if d is None or not amounts:
            continue
        # The balance column (if any) is already excluded, so the first remaining
        # amount is the transaction amount — avoids "last amount wins".
        amount_col = next(col for col in amount_cols if col in amounts)
        role = roles.get(amount_col)
        if amounts[amount_col] == 0 and role in ("debit", "credit"):
            # Only an explicit opposite side can replace a zero placeholder.
            opposite_role = "credit" if role == "debit" else "debit"
            amount_col = next(
                (col for col in amount_cols
                 if roles.get(col) == opposite_role and amounts.get(col, 0) != 0),
                amount_col,
            )
        amount = amounts[amount_col]
        if not amount or not math.isfinite(amount):
            continue
        desc = " ".join(desc_parts).strip() or "Bank transaction"
        transaction = {"date": d, "description": desc, "amount": amount, "currency": "EUR"}
        out.append(_TableTransaction(transaction, roles.get(amount_col) == "credit",
                                     cells[amount_col]))
    return out


def _add_oversized_table_rows(rows, table_rows):
    """Keep table-only rows an alternate extraction of the same page missed."""
    if not table_rows:
        return rows

    def key(row):
        # Spaces, memo lines and debit headers can change text or signs between
        # strategies. Count occurrences so equal payments are kept separately.
        return row.data["date"], abs(row.data["amount"])

    matches = {}
    for index in reversed(range(len(rows))):
        matches.setdefault(key(rows[index]), []).append(index)
    for row in table_rows:
        indexes = matches.get(key(row))
        if indexes:
            index = indexes.pop()
            # Preserve a credit label whichever layout identified it.
            if row.is_credit or not rows[index].is_credit:
                rows[index] = row
        else:
            rows.append(row)
    return rows


def _extract_tables(page, settings):
    try:
        try:
            return page.extract_tables(settings) or []
        except TypeError:
            # pdfplumber mocks / older versions without table-settings support.
            return page.extract_tables() or []
    except Exception:
        return []


def _first_table_date(row):
    return next((date for cell in row if (date := _parse_date_token(cell))), None)


def _has_reference_header(table):
    for row in table:
        if _first_table_date(row) is not None:
            break
        if any(_REFERENCE_WORDS.search(str(cell or "")) for cell in row):
            return True
    return False


def _space_grouped_amount(cell):
    _, amount = _strip_sign_and_currency(cell)
    return _SPACE_THOUSANDS_RE.fullmatch(amount.lstrip("+- \t")) is not None


def _complete_clipped_amounts(table, preserved_table, roles):
    """Restore a final amount clipped by the table's inferred right edge."""
    if roles & {"debit", "credit", "balance"}:
        return table

    preserved_rows = (row for row in preserved_table if _first_table_date(row) is not None)
    repairs = []
    saw_incomplete_number = False
    for index, row in enumerate(table):
        date = _first_table_date(row)
        if date is None:
            continue
        preserved_row = next(preserved_rows)
        if len(row) < 3 or len(preserved_row) != 2:
            continue
        # The original columns identify the full merchant text and the start
        # of the amount, even when the alternate layout has them in one cell.
        if _parse_date_token(row[0]) != date or _parse_date_token(preserved_row[0]) != date:
            continue
        description = " ".join(" ".join(cell.split()) for cell in row[1:-1] if cell)
        combined = " ".join(str(preserved_row[1] or "").split())
        clipped = "".join(str(row[-1] or "").split())
        if not (description and combined.startswith(description + " ") and clipped):
            continue
        amount = combined[len(description) + 1:]
        compact = "".join(amount.split())
        if not _space_grouped_amount(amount) or not compact.startswith(clipped) or compact == clipped:
            continue
        saw_incomplete_number |= not _is_pure_amount_cell(str(row[-1]))
        repairs.append((index, amount))

    if not saw_incomplete_number:
        return table

    repaired = [list(row) for row in table]
    for index, amount in repairs:
        repaired[index][-1] = amount
    return repaired


def _borderless_transactions(page, tables, settings):
    """Retry word alignment where an amount may span multiple words."""
    rows = [_parse_table_rows(table) for table in tables]
    preserved_tables = _extract_tables(page, {**settings, "text_keep_blank_chars": True})
    if len(preserved_tables) != len(tables):
        return [row for batch in rows for row in batch]

    for index, (table, preserved_table) in enumerate(zip(tables, preserved_tables)):
        original_dates = [_first_table_date(row) for row in table]
        preserved_dates = [_first_table_date(row) for row in preserved_table]
        if [date for date in original_dates if date] != [date for date in preserved_dates if date]:
            continue

        original_roles = set(_classify_columns(table).values())
        preserved_roles = set(_classify_columns(preserved_table).values())
        repaired = _complete_clipped_amounts(table, preserved_table, original_roles | preserved_roles)
        if repaired is not table:
            rows[index] = _parse_table_rows(repaired)
            continue

        preserved_rows = _parse_table_rows(preserved_table)
        amounts = [row.amount_cell for row in preserved_rows]
        grouped_amounts = [amount for amount in amounts if _space_grouped_amount(amount)]
        # Two unsigned adjacent numbers can be a reference and a valid amount.
        # A sign or a recognized amount column can corroborate the grouping.
        signed_amount = any(
            amount.startswith("+") or _parse_amount_token(amount) < 0
            for amount in grouped_amounts
        )
        labeled_amount = ("amount" in original_roles
                          or {"debit", "credit"} <= preserved_roles)
        if not (
                grouped_amounts
                and (signed_amount or labeled_amount)
                and not _has_reference_header(table)
                and not _has_reference_header(preserved_table)
                and all(_is_pure_amount_cell(amount) for amount in amounts)
                and original_roles <= preserved_roles):
            continue
        original_counts = Counter(row.data["date"] for row in rows[index])
        preserved_counts = Counter(row.data["date"] for row in preserved_rows)
        if original_counts <= preserved_counts:
            rows[index] = preserved_rows

    return [row for batch in rows for row in batch]


def find_statement_currency(text: str) -> str | None:
    """The currency that the text of a statement names, or None when it names
    none or more than one.

    A line after the first transaction can belong to a purchase abroad or to a
    second account. It can only make the currency unclear, not decide it."""
    from ingestion.receipt.currency_extractor import currencies_in

    lines: list[str] = []
    for line in unicodedata.normalize("NFC", text).splitlines():
        line = _DINAR_RE.sub("RSD", line).strip()
        # A header cell can have its currency on a second line.
        if lines and line and all(
                len(word.strip("()[].")) <= 3 and currencies_in(word) for word in line.split()):
            lines[-1] += " " + line
        elif line:
            lines.append(line)

    before, found = set(), set()
    in_transactions = False
    for line in lines:
        starts_with_date = any(rx.match(line) for rx in _DATE_RES)
        dated = _parse_date_token(line) is not None
        for rx in _DATE_RES:
            line = rx.sub(" ", line)
        amounts = [(t, a) for t in line.split() if (a := _parse_amount_token(t)) is not None]
        if dated and _money_tokens(amounts) and not _is_noise(line):
            in_transactions = True
            continue
        if (starts_with_date or not _CURRENCY_LINE_RE.search(line)
                or _NOT_CURRENCY_LINE_RE.search(line)):
            continue
        codes = currencies_in(_TAGGED_AMOUNT_RE.sub(" ", line))
        found |= codes
        if not in_transactions:
            before |= codes
    return found.pop() if len(found) == 1 and before == found else None


def extract_transactions_from_pdf(pdf_bytes: bytes) -> pd.DataFrame:
    """Open a PDF with pdfplumber and pull transactions from tables or text.

    Returns the normalized DataFrame (date, description, amount, currency).
    Its credit_rows attribute contains the indices of transactions read from
    an explicit credit column. The currency column is always EUR; the currency
    that the statement names is in the statement_currency attribute, or None.
    """
    pages = []  # table rows and, when needed, fallback text for each page
    page_texts = []
    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except Exception as e:
        import logging as _log
        _log.getLogger(__name__).warning("PDF open failed: %s", e)
        return pd.DataFrame(columns=["date", "description", "amount", "currency"])
    with pdf:
        for page in pdf.pages:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            page_texts.append(text)
            oversized_rows = []
            for settings in _TABLE_SETTINGS:
                tables = _extract_tables(page, settings)
                if settings["vertical_strategy"] == "text" and tables:
                    rows = _borderless_transactions(page, tables, settings)
                else:
                    rows = [row for table in tables for row in _parse_table_rows(table)]
                if any(abs(row.data["amount"]) <= MAX_AMOUNT for row in rows):
                    pages.append((_add_oversized_table_rows(rows, oversized_rows), None))
                    break
                # Keep the first oversized-only result while trying the remaining
                # layout and text for valid rows from the same page.
                if rows and not oversized_rows:
                    oversized_rows = rows
            else:
                pages.append((oversized_rows, text))
    texts = iter(_join_space_thousands([text for _, text in pages if text is not None]))
    all_rows = []
    credit_rows = []
    for rows, text in pages:
        if text is not None:
            text_rows = [
                _TableTransaction(row, False, "")
                for row in parse_text_lines(next(texts), join_spaces=False)
            ]
            rows = _add_oversized_table_rows(text_rows, rows)
        for row in rows:
            if row.is_credit:
                credit_rows.append(len(all_rows))
            all_rows.append(row.data)
    df = pd.DataFrame(all_rows, columns=["date", "description", "amount", "currency"])
    clean = df.dropna(subset=["date", "amount"])
    clean.attrs["credit_rows"] = tuple(credit_rows)
    clean.attrs["statement_currency"] = find_statement_currency("\n".join(page_texts))
    return clean
