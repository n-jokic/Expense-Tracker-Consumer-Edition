"""Golden-fixture drift gates (Phase 0).

- The committed fixtures under protocol/golden/ must match what the CURRENT
  Python engine produces (tools/golden_gen.py --check). Any money-math change
  that does not regenerate fixtures fails here first -- before the TypeScript
  mirror can silently diverge.
- The fixture document must stay well-formed for the mobile consumer:
  both case families populated and at least one error-path case present.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "tools" / "golden_gen.py"
MONEY = ROOT / "protocol" / "golden" / "money.json"


def test_golden_fixtures_match_current_engine() -> None:
    res = subprocess.run(
        [sys.executable, str(GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "golden fixtures drifted from domain/money.py; "
        f"regenerate with: python tools/golden_gen.py\n{res.stdout}{res.stderr}"
    )


def test_golden_money_document_shape() -> None:
    doc = json.loads(MONEY.read_text(encoding="utf-8"))
    assert len(doc["cases"]["to_eur"]) >= 20
    assert len(doc["cases"]["get_rates"]) >= 5
    assert any("expect_error_prefix" in c for c in doc["cases"]["to_eur"])
    assert doc["constants"]["default_rates"]["EUR"] == 1.0
