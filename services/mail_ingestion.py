"""
services/mail_ingestion.py — paste-flow email staging (#26 E5).

Parses pasted order/shipping/subscription email text with the SAME extractors
the receipt pipeline uses (ocr.guess_total_amount, the line-item grammar,
bank_import's keyword category map) and produces structured candidates:

    {"description", "amount", "currency", "category", "subcategory",
     "date", "confidence", "other_amount"}

``currency`` is None when the text does not name one clearly (NJO-194).
``other_amount`` is the second reading of an unclear amount, else None (NJO-229).

Nothing books silently: the UI renders per-candidate Accept/Discard cards and
Accept routes through services.commands.add_expense (audited, undoable).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from html import unescape

_DATE_PATTERNS = (
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),          # 2026-08-22
    re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b"),        # 22.08.2026
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"),         # 8/22/2026 (US)
)

_ORDER_NOISE = ("order", "shipping", "delivery", "invoice", "total",
                "vat", "tax", "subtotal", "discount")


def _find_date(text: str) -> date | None:
    for pat in _DATE_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        try:
            a, b, c = (int(m.group(i)) for i in (1, 2, 3))
            if pat is _DATE_PATTERNS[1]:
                return date(c, b, a)            # dd.mm.yyyy
            if pat is _DATE_PATTERNS[2]:
                return date(c, a, b)            # mm/dd/yyyy US order mails
            return date(a, b, c)
        except ValueError:
            continue
    return None


def _categorize(description: str) -> tuple[str, str]:
    try:
        from services.bank_import_commands import categorize_expense
        cat, sub = categorize_expense(str(description))
        return str(cat or "Other"), str(sub or "")
    except Exception:
        return "Other", ""


def _confidence(item_amounts: bool, has_date: bool,
                desc_len: int) -> float:
    score = 0.45
    if item_amounts:
        score += 0.25
    if has_date:
        score += 0.15
    if desc_len >= 3:
        score += 0.15
    return round(min(score, 1.0), 2)


# The word or sign directly before and after an amount, on the same line.
_TAG = r"[^\W\d_]{0,3}[$£¥\u20a0-\u20cf]|[^\W\d_]{2,3}"
_TAG_BEFORE = re.compile(rf"(?<![^\W\d_])({_TAG})[^\S\n]*$")
_TAG_AFTER = re.compile(rf"[^\S\n]*({_TAG})(?![^\W\d_])")


def _currency_reader(text: str):
    """Returns a function that gives the currency of an amount of the text, or
    None when it is not clear.

    The currency is the one written at the amount, else the only one of all
    amounts. Other words do not count: "din" is also Romanian for "from", and
    "Ron" is a name."""
    from domain.money import SUPPORTED_CURRENCIES
    from ingestion.receipt.currency_extractor import currencies_in
    from ocr import _AMOUNT_RE, _DATE_RE, join_space_thousands
    from pdf_import import _parse_amount_core

    signs = {sign: code for code, sign in SUPPORTED_CURRENCIES.items()}
    joined, doubtful = join_space_thousands(text)
    text = _DATE_RE.sub(" ", "\n".join([joined, *doubtful.values()]))
    found: dict[float, set] = {}  # None stands for a currency we do not know
    for m in _AMOUNT_RE.finditer(text):
        codes = found.setdefault(_parse_amount_core(m.group()), set())
        before = _TAG_BEFORE.search(text[max(0, m.start() - 8):m.start()])
        after = _TAG_AFTER.match(text[m.end():m.end() + 8])
        for tag in (before, after):
            word = tag[1] if tag else ""
            if not word or word == "Ron" or (tag is before and word == "din"):
                continue
            known = {signs[word]} if word in signs else currencies_in(word)
            codes |= known
            if not known and (not word.isalpha() or (tag is after and word.isupper()
                                                     and len(word) == 3)):
                codes.add(None)
    everywhere = set().union(*found.values())

    def currency_of(amount: float) -> str | None:
        codes = found.get(amount) or everywhere
        return next(iter(codes)) if len(codes) == 1 else None
    return currency_of


def parse_email_text(text: str | None) -> list[dict]:
    """Turn pasted email text into booking candidates (never writes)."""
    raw = unescape(str(text or "")).strip()
    if not raw:
        return []
    from ocr import guess_total_amount
    from ingestion.receipt.line_item_extractor import extract_line_items

    found_date = _find_date(raw)
    currency_of = _currency_reader(raw)
    candidates: list[dict] = []

    # 1) structured product rows via the receipt grammar
    try:
        items = extract_line_items(raw) or []
    except Exception:
        items = []
    low_total = None
    try:
        low_total = guess_total_amount(raw)
    except Exception:
        low_total = None

    for it in items:
        desc = str(it.get("description") or "").strip()
        amt = it.get("line_total")
        if not desc or amt is None:
            continue
        try:
            amt_f = round(float(str(amt).replace(",", ".")), 2)
        except (TypeError, ValueError):
            continue
        if amt_f <= 0:
            continue
        cat, sub = _categorize(desc)
        candidates.append({
            "description": desc[:80],
            "amount": amt_f,
            "currency": currency_of(amt_f),
            "category": cat,
            "subcategory": sub,
            "date": found_date,
            "confidence": _confidence("other_total" not in it, found_date is not None,
                                      len(desc)),
            "other_amount": it.get("other_total"),
        })

    # 2) fallback: no item rows parsed but a total exists -> one candidate
    if not candidates and low_total and low_total > 0:
        first_lines = [ln.strip() for ln in raw.splitlines()
                       if ln.strip() and not any(k in ln.lower()
                                                 for k in _ORDER_NOISE)]
        subject = next((ln for ln in first_lines if len(ln) >= 3),
                       "Email order")
        cat, sub = _categorize(subject)
        candidates.append({
            "description": subject[:80],
            "amount": round(float(low_total), 2),
            "currency": currency_of(low_total),
            "category": cat,
            "subcategory": sub,
            "date": found_date,
            "confidence": _confidence(False, found_date is not None,
                                      len(subject)),
            "other_amount": None,
        })

    # dedupe identical description+amount rows; newest parse wins
    seen: set[tuple] = set()
    out: list[dict] = []
    for c in candidates:
        key = (str(c["description"]).lower(), round(float(c["amount"]), 2))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out
