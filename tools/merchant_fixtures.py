"""
merchant_fixtures.py -- pin domain/merchant.py normalization for TS.

Covers the docstring examples, accent folding, masked cards, store
IDs, transaction IDs, suffix words, alias table hits and every
match_merchant confidence/source branch.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'mc_probe'))
(ROOT / 'data' / '_golden_tmp' / 'mc_probe').mkdir(parents=True, exist_ok=True)

from domain.merchant import match_merchant, normalize_merchant

OUT = ROOT / 'protocol' / 'golden' / 'merchants.json'

RAW_CASES = [
    "LIDL SRBIJA DOO #0183 BEOGRAD",
    "LIDL-183",
    "LIDL PROD 0183",
    "POS PURCHASE KAUFALND 12",
    "McDonald's",
    "BURGER KING NOVİ SAD",
    "KFC *1234 TERMINAL 7",
    "IDEA no. 456",
    "MAXI store 22 Beograd",
    "cafe ŠĐČĆŽ",
    "TX ABC123456789 shop",
    "DIS d.o.o.",
    "",
]

MATCH_KNOWN = ["Lidl", "Kaufland", "Burger King", "Cafe Sdccz"];


def build_document() -> dict:
    norm_out = []
    for raw in RAW_CASES:
        norm_out.append({"raw": raw, "normalized": normalize_merchant(raw)})
    match_out = []
    for raw in RAW_CASES:
        m = match_merchant(raw, MATCH_KNOWN)
        match_out.append({"raw": m.raw, "normalized": m.normalized,
                          "canonical": m.canonical,
                          "confidence": m.confidence, "source": m.source})
    return {
        "meta": {"source": "domain/merchant.py"},
        "normalize": norm_out,
        "matches": match_out,
        "known_list": MATCH_KNOWN,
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
