"""
ocr.py — Receipt scanning compatibility façade (Phase 5 O12).

New pipeline: ingestion.receipt.service.analyze_receipt
This module re-exports that implementation while preserving the legacy
Tesseract helpers (ocr_image, extract_amounts, guess_total_amount,
guess_merchant) for tests and existing imports.
"""

import os
import re
import shutil

# Amounts: decimal forms (12,50 / 1.234,56 / 1,234.56) AND pure thousands
# groups (Serbian "1.234" = 1234). Bare integers (quantities, times) do not
# match.
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(?:"
    r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?"   # 1.234  or  1.234,56
    r"|\d{1,3}(?:[.,]\d{3})*[.,]\d{2}"       # 12,50  or  1.234,56
    r"|\d+[.,]\d{2}"                          # 1234,56
    r")(?![\d.,])"
)
# "12 990,00": one plain or no-break space for thousands. Wider gaps are columns.
# At most three groups: without a limit, a long row of groups takes minutes.
_NUMBER_RE = re.compile(
    r"(?P<spaced>(?:(?<![\w.,/])(?<!\w-)(?<!\d:)|(?<=RSD|EUR|USD|CHF|GBP|din))"
    r"[1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3}){1,3}[.,]\d{2}(?!\d|[.,]\d))"
    r"|" + _AMOUNT_RE.pattern
)
# In front of a price there is a sign, a currency or "2 x", not a quantity.
_BEFORE_PRICE_RE = re.compile(
    r"(?:[:=(+\-\u2212\u2013€$£]|\d\s*[x×*]|\b(?:rsd|eur|usd|chf|gbp|din\.?))$", re.I)
_DATE_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b")
_TOTAL_KEYS = ("total", "ukupno", "suma", "svega", "amount due",
               "to pay", "grand total", "плати", "укупно")


def _find_tesseract() -> str | None:
    r"""Locate the Tesseract binary on Windows."""
    exe = shutil.which("tesseract")
    if exe:
        return exe
    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
    ]
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key_path in (r"SOFTWARE\Tesseract-OCR",
                             r"SOFTWARE\WOW6432Node\Tesseract-OCR"):
                try:
                    with winreg.OpenKey(root, key_path) as k:
                        for value_name in ("InstallDir", "Path"):
                            try:
                                install_dir, _ = winreg.QueryValueEx(k, value_name)
                            except OSError:
                                continue
                            if install_dir:
                                candidates.append(
                                    os.path.join(str(install_dir), "tesseract.exe"))
                except OSError:
                    pass
    except Exception:
        pass
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


_OCR_TIMEOUT_S = 30


def ocr_image(image_bytes: bytes):
    """Run Tesseract with the same upload limits and a killable child timeout."""
    try:
        import pytesseract
        tesseract = _find_tesseract()
        if not tesseract:
            return None, "ocr_not_installed"
        pytesseract.pytesseract.tesseract_cmd = tesseract
        from ingestion.receipt.preprocess import preprocess_image
        img = preprocess_image(image_bytes, stage="pass2")
        text = pytesseract.image_to_string(img, timeout=_OCR_TIMEOUT_S)
        return (text.strip() if text else None), None
    except ValueError:
        return None, "invalid_image"
    except Exception:
        return None, "ocr_failed"


def join_space_thousands(text: str) -> tuple[str, dict[int, str]]:
    """Write "12 990,00" as "12990,00" (NJO-229).

    "Mleko 2 350,40" can also be 2 pieces at 350,40. The number stays apart only
    when the amount next to it proves that: "2 350,40 700,80" or "350,40 2 700,80".
    Also returns {line index: the line with its doubtful numbers left apart}."""
    from pdf_import import _parse_amount_core
    lines, doubtful = [], {}
    for index, line in enumerate(text.splitlines()):
        is_total = any(k in line.lower() for k in _TOTAL_KEYS)
        numbers = list(_NUMBER_RE.finditer(line))
        values = [_parse_amount_core("".join(m.group().split())) for m in numbers]
        joined, apart, end = "", "", 0
        for i, m in enumerate(numbers):
            whole = split = m.group()
            if m["spaced"]:
                quantity, *groups = whole.split()
                whole, price = quantity + "".join(groups), "".join(groups)
                split = f"{quantity} {price}"
                front = line[max(0, m.start() - 40):m.start()].rstrip()
                before = values[i - 1] if i else None
                after = values[i + 1] if i + 1 < len(numbers) else None
                count, unit = int(quantity), _parse_amount_core(price)
                if (round(count * unit, 2) == after
                        or before and round(count * before, 2) == unit):
                    whole, values[i] = split, unit
                elif (is_total or price[0] == "0"   # nobody writes 2 x 050,40
                        or _BEFORE_PRICE_RE.search(front)
                        # "2 x 1 289,99 2 579,98": the 2 is already in front
                        or before and re.search(rf"\b{values[i] / before:.6g}\b", front)):
                    split = whole
            joined += line[end:m.start()] + whole
            apart += line[end:m.start()] + split
            end = m.end()
        lines.append(joined + line[end:])
        if apart != joined:
            doubtful[index] = apart + line[end:]
    return "\n".join(lines), doubtful


def extract_amounts(text: str) -> list[float]:
    """Parse amounts; dates stripped first."""
    from pdf_import import _parse_amount_core
    out = []
    if not text:
        return out
    cleaned = _DATE_RE.sub(" ", join_space_thousands(text)[0])
    for m in _AMOUNT_RE.finditer(cleaned):
        val = _parse_amount_core(m.group())
        if val is not None and 0.01 <= val <= 1_000_000:
            out.append(val)
    return out


def guess_total_amount(text: str) -> float | None:
    """Best guess for receipt total: total-line else largest."""
    amounts = extract_amounts(text)
    if not amounts:
        return None
    for line in text.splitlines():
        if any(k in line.lower() for k in _TOTAL_KEYS):
            line_amounts = extract_amounts(line)
            if line_amounts:
                return max(line_amounts)
    return max(amounts)


def guess_merchant(text: str) -> str | None:
    """First meaningful line that looks like a merchant name."""
    for line in text.splitlines():
        s = line.strip()
        if not s or len(s) < 3 or len(s) > 60:
            continue
        if extract_amounts(s):
            continue
        if any(k in s.lower() for k in _TOTAL_KEYS):
            continue
        if re.fullmatch(r"[\d./\-:\s]+", s):
            continue
        return s
    return None


def analyze_receipt(image_bytes: bytes, expenses_df=None, user_id=None,
                    user_locale=None, default_currency="EUR", *,
                    ocr_runner=None, ocr_engine_version=None) -> dict:
    """Compatibility façade — delegates to ingestion.receipt.service."""
    from ingestion.receipt.service import analyze_receipt as _svc
    return _svc(image_bytes, expenses_df=expenses_df, user_id=user_id,
                user_locale=user_locale, default_currency=default_currency,
                ocr_runner=ocr_runner, ocr_engine_version=ocr_engine_version)
