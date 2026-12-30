"""
bankimport_fixtures.py -- pin bank_import keyword categorizer and

format detection for TS parity.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
import pandas as pd  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'bi_probe'))
(ROOT / 'data' / '_golden_tmp' / 'bi_probe').mkdir(parents=True, exist_ok=True)

from services.bank_import_commands import (categorize_expense,
                                           detect_bank_format)

OUT = ROOT / 'protocol' / 'golden' / 'bankimport.json'

DESC_CASES = [
    "LIDL SRBIJA DOO",
    "Kaufland #0183",
    "BURGER KING NOVI SAD",
    "bp petrol station",
    "bp",
    "Visegrad castle ticket",
    "coffee to go",
    "Netflix subscription",
    "random text here",
    "",
    "Wolt delivery",
    "world class fitness",
    # A keyword inside a longer word is no match (NJO-140).
    "TAXI BEOGRAD",
    "CURRENT ACCOUNT FEE",
    "DIGITAL OCEAN",
    "LAS VEGAS HOTEL",
    "WATERSTONES BOOKS",
    "STEAMBOAT TOUR",
    "DIGITAL OCEAN DIGI MOBIL",
    # Several words, symbols and digits next to the keyword.
    "Credit card payment",
    "H&M 0123",
    "NIS PETROL 123",
    "NETFLIX.COM",
    "UBER*TRIP",
    "GOOGLE_ADS",
    "LIDL0183",
    "BP#123",
    "McDonald's",
    # Endings and one-word names that have their own entry.
    "MCDONALDS 45",
    "GLOVOAPP",
    "STEAMGAMES.COM",
    "Otplata kredita",
    "SRBIJAGAS NOVI SAD",
    "Taxes",
    # Letters outside a-z, also as a letter plus a separate mark.
    "GAŠA PEKARA",
    "ČGAS",
    "GASŽ",
    "PETROL ŠABAC",
    "GAS\u030c",
    "ГАС GAS",
    "ЖGAS",
    "GAS²",
]

# label, columns
FORMAT_CASES = [
    ("revolut", ["Started Date", "Description", "Amount"]),
    ("n26", ["Payee", "Amount (EUR)", "Date"]),
    ("wise", ["Source Amount", "Source Currency", "Target Amount"]),
    ("generic", ["Date", "Details", "Value"]),
]


def build_document() -> dict:
    cats = []
    for desc in DESC_CASES:
        cat, sub = categorize_expense(desc)
        cats.append({"description": desc, "category": cat, "subcategory": sub})
    fmts = []
    for label, cols in FORMAT_CASES:
        df = pd.DataFrame(columns=cols)
        fmts.append({"label": label, "columns": cols,
                     "detected": detect_bank_format(df)})
    return {
        "meta": {"source": "bank_import.categorize_expense + detect_bank_format"},
        "categorize": cats,
        "formats": fmts,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2,
                         ensure_ascii=False)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2,
                              ensure_ascii=False) + '\n', encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)))


if __name__ == "__main__":
    main()
