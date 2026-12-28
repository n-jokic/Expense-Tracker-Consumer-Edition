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
SYNC_GEN = ROOT / "tools" / "sync_fixtures.py"
SYNC = ROOT / "protocol" / "golden" / "sync.json"
ASK_GEN = ROOT / "tools" / "ask_fixtures.py"
ASK = ROOT / "protocol" / "golden" / "ask.json"
CAT_GEN = ROOT / "tools" / "categorizer_fixtures.py"
CAT = ROOT / "protocol" / "golden" / "categorizer.json"
FC_GEN = ROOT / "tools" / "forecast_fixtures.py"
FC = ROOT / "protocol" / "golden" / "forecast.json"
INS_GEN = ROOT / "tools" / "insights_fixtures.py"
INS = ROOT / "protocol" / "golden" / "insights.json"
TV_GEN = ROOT / "tools" / "travel_fixtures.py"
TV = ROOT / "protocol" / "golden" / "travel.json"
INC_GEN = ROOT / "tools" / "income_fixtures.py"
INC = ROOT / "protocol" / "golden" / "income.json"
GAM_GEN = ROOT / "tools" / "gamification_fixtures.py"
GAM = ROOT / "protocol" / "golden" / "gamification.json"
REC_GEN = ROOT / "tools" / "recurring_fixtures.py"
REC = ROOT / "protocol" / "golden" / "recurring.json"
SAL_GEN = ROOT / "tools" / "salary_fixtures.py"
SAL = ROOT / "protocol" / "golden" / "salary.json"
AA_GEN = ROOT / "tools" / "autoalloc_fixtures.py"
AA = ROOT / "protocol" / "golden" / "autoalloc.json"
SAV_GEN = ROOT / "tools" / "savings_fixtures.py"
SAV = ROOT / "protocol" / "golden" / "savings.json"
WL_GEN = ROOT / "tools" / "wishlist_fixtures.py"
WL = ROOT / "protocol" / "golden" / "wishlist.json"
TERM_GEN = ROOT / "tools" / "term_fixtures.py"
TERM = ROOT / "protocol" / "golden" / "terms.json"
LN_GEN = ROOT / "tools" / "loan_fixtures.py"
LN = ROOT / "protocol" / "golden" / "loans.json"
SP_GEN = ROOT / "tools" / "split_fixtures.py"
SP = ROOT / "protocol" / "golden" / "loansplit.json"
BUD_GEN = ROOT / "tools" / "budgets_fixtures.py"
BUD = ROOT / "protocol" / "golden" / "budgets.json"
MC_GEN = ROOT / "tools" / "merchant_fixtures.py"
MC = ROOT / "protocol" / "golden" / "merchants.json"
BI_GEN = ROOT / "tools" / "bankimport_fixtures.py"
BI = ROOT / "protocol" / "golden" / "bankimport.json"
PL_GEN = ROOT / "tools" / "pools_fixtures.py"
PL = ROOT / "protocol" / "golden" / "pools.json"
TX_GEN = ROOT / "tools" / "taxonomy_fixtures.py"
TXX = ROOT / "protocol" / "golden" / "taxonomymigration.json"
MS_GEN = ROOT / "tools" / "milestones_fixtures.py"
MS = ROOT / "protocol" / "golden" / "milestones.json"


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


def test_sync_golden_fixtures_match_current_api() -> None:
    """Sync v4: the captured API artifact must match what the CURRENT
    server produces — a protocol change fails here before the TypeScript
    sync client can silently diverge."""
    res = subprocess.run(
        [sys.executable, str(SYNC_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=180,
    )
    assert res.returncode == 0, (
        "sync golden fixtures drifted from api.py/sync_core; "
        f"regenerate with: python tools/sync_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_sync_matrix_fixture_matches_current_api() -> None:
    """The recorded two-phone conversation that the phone client replays."""
    res = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "sync_matrix_fixtures.py"), "--check"],
        capture_output=True, text=True, cwd=ROOT, timeout=180)
    assert res.returncode == 0, (
        "sync matrix drifted from api.py/sync_core; regenerate with: "
        f"python tools/sync_matrix_fixtures.py\n{res.stdout}{res.stderr}")


def test_ask_golden_fixtures_match_current_router() -> None:
    """T0 port drift gate: the TS ask engine must replay what ai/router.py
    produces TODAY; a routing-table or repair change fails here first."""
    res = subprocess.run(
        [sys.executable, str(ASK_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "ask golden fixtures drifted from ai/router.py; regenerate with: "
        f"python tools/ask_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_ask_golden_document_shape() -> None:
    doc = json.loads(ASK.read_text(encoding="utf-8"))
    assert len(doc["cases"]) >= 10
    tools_routed = {c["tool"] for c in doc["cases"] if c["tool"]}
    assert "aggregate_spending" in tools_routed
    assert "__series__" in tools_routed
    cashflow = next(c for c in doc["cases"] if c.get("january_args"))
    assert cashflow["args"]["month"] != cashflow["january_args"]["month"]


def test_categorizer_golden_matches_current_model() -> None:
    """Inference-port drift gate: exported weights must match what the
    CURRENT training pipeline produces (deterministic corpus)."""
    res = subprocess.run(
        [sys.executable, str(CAT_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=180,
    )
    assert res.returncode == 0, (
        "categorizer goldens drifted from forecasting.py; regenerate with: "
        f"python tools/categorizer_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_forecast_golden_matches_current_primitives() -> None:
    """Burn-rate projection drift gate (mobile offline forecast parity)."""
    res = subprocess.run(
        [sys.executable, str(FC_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "forecast goldens drifted from forecasting.py; regenerate with: "
        f"python tools/forecast_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_insights_golden_matches_current_scans() -> None:
    """Rule-scan drift gate (mobile offline insights parity)."""
    res = subprocess.run(
        [sys.executable, str(INS_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "insights goldens drifted from finance_queries.py; regenerate with: "
        f"python tools/insights_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_travel_golden_matches_current_primitives() -> None:
    """Trip pacing / windowed-spend drift gate (#14 mobile parity)."""
    res = subprocess.run(
        [sys.executable, str(TV_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "travel goldens drifted from utils.py; regenerate with: "
        f"python tools/travel_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_income_golden_matches_current_dedup() -> None:
    """IncomeTemplate Log-now dedup drift gate (#25 mobile parity)."""
    res = subprocess.run(
        [sys.executable, str(INC_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "income goldens drifted from notifications.py; regenerate with: "
        f"python tools/income_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_gamification_golden_matches_current_evaluators() -> None:
    """Streak/milestone drift gate (mobile rewards parity)."""
    res = subprocess.run(
        [sys.executable, str(GAM_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "gamification goldens drifted from gamification.py; regenerate with: "
        f"python tools/gamification_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_recurring_golden_matches_current_board() -> None:
    """Recurring dedup/due-status drift gate (mobile board parity)."""
    res = subprocess.run(
        [sys.executable, str(REC_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "recurring goldens drifted; regenerate with: "
        f"python tools/recurring_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_salary_cycle_golden_matches_current_engine() -> None:
    """Salary-cycle drift gate (mobile period bounds parity)."""
    res = subprocess.run(
        [sys.executable, str(SAL_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "salary goldens drifted from domain/periods.py; regenerate with: "
        f"python tools/salary_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_autoalloc_golden_matches_current_planner() -> None:
    """Auto-allocation split drift gate (phone preview parity)."""
    res = subprocess.run(
        [sys.executable, str(AA_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "autoalloc goldens drifted from services/commands.py; regenerate: "
        f"python tools/autoalloc_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_savings_timeline_golden_matches_current_engine() -> None:
    """FIN-04 goal-timeline drift gate (mobile savings parity)."""
    res = subprocess.run(
        [sys.executable, str(SAV_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "savings goldens drifted from finance.py; regenerate with: "
        f"python tools/savings_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_wishlist_golden_matches_current_labels() -> None:
    """Funding-summary label drift gate (mobile wishlist parity)."""
    res = subprocess.run(
        [sys.executable, str(WL_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "wishlist goldens drifted from purchase_commands.py; regenerate: "
        f"python tools/wishlist_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_term_golden_matches_current_chain() -> None:
    """FIN-05 term-payout drift gate (mobile term accounts parity)."""
    res = subprocess.run(
        [sys.executable, str(TERM_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "term goldens drifted from finance.py; regenerate with: "
        f"python tools/term_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_loan_schedule_golden_matches_current_engine() -> None:
    """Loan-simulator drift gate (mobile loans board parity)."""
    res = subprocess.run(
        [sys.executable, str(LN_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "loan goldens drifted from finance.py; regenerate with: "
        f"python tools/loan_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_loan_split_golden_matches_current_engine() -> None:
    """Payment-split drift gate (mobile log-payment preview parity)."""
    res = subprocess.run(
        [sys.executable, str(SP_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "split goldens drifted from finance.py; regenerate with: "
        f"python tools/split_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_budgets_golden_matches_current_board() -> None:
    """Budget-board drift gate (mobile budgets parity)."""
    res = subprocess.run(
        [sys.executable, str(BUD_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "budget goldens drifted from utils.py; regenerate with: "
        f"python tools/budgets_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_merchant_golden_matches_current_normalizer() -> None:
    """Merchant-normalization drift gate (mobile OCR/categorizer parity)."""
    res = subprocess.run(
        [sys.executable, str(MC_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "merchant goldens drifted from domain/merchant.py; regenerate with: "
        f"python tools/merchant_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_bankimport_golden_matches_current_rules() -> None:
    """Keyword-categorizer + format-detection drift gate (mobile parity)."""
    res = subprocess.run(
        [sys.executable, str(BI_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "bankimport goldens drifted from bank_import.py; regenerate with: "
        f"python tools/bankimport_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_pools_golden_matches_current_sums() -> None:
    """Fun/travel pool-sum drift gate (mobile rewards/travel parity)."""
    res = subprocess.run(
        [sys.executable, str(PL_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "pools goldens drifted from utils.py; regenerate with: "
        f"python tools/pools_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_taxonomy_migration_golden_matches_current_remaps() -> None:
    """Taxonomy-migration drift gate (mobile legacy-row parity)."""
    res = subprocess.run(
        [sys.executable, str(TX_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "taxonomy goldens drifted from domain/taxonomy.py; regenerate with: "
        f"python tools/taxonomy_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_milestones_golden_matches_current_catalog() -> None:
    """Milestone-catalog + earned-evaluation drift gate (mobile parity)."""
    res = subprocess.run(
        [sys.executable, str(MS_GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert res.returncode == 0, (
        "milestone goldens drifted from gamification.py; regenerate with: "
        f"python tools/milestones_fixtures.py\n{res.stdout}{res.stderr}"
    )


def test_sync_v4_golden_document_shape() -> None:
    doc = json.loads(SYNC.read_text(encoding="utf-8"))
    assert doc["sync_applied_count"] == 9
    assert doc["sync_failed_count"] == 0
    # r29: create with an id owned by ANOTHER user must apply via remap —
    # the client learns the new id through new_id, never a silent failure.
    assert doc["expense_remapped"] is True
    assert doc["expense_new_id_len36"] is True
    # Server-side EUR recompute pinned: client sent plausible-but-wrong
    # values; the stored rows carry the recomputed ones.
    assert doc["loan_row"]["principal_eur"] == 5000.0
    assert abs(doc["holding_row"]["cost_eur"] - 1851.8519) < 1e-6
    assert len(doc["snapshot_tables"]) == 9
    # Second sync (same null `since`): the v2 endpoint uses the server-stored
    # device cursor — timestamped tables return an empty delta; stamp-less
    # tables (loans/holdings/recurring) and dashboards (authoritative,
    # stamp-exempt) re-send and rely on id dedup.
    d = doc["second_sync_delta"]
    for t in ("expenses", "income", "savings", "savings_accounts", "trips"):
        assert d[t] == 0, f"{t} should not re-send"
    for t in ("loans", "holdings", "recurring"):
        assert d[t] >= 1, f"{t} must be present"
    assert d["dashboards"] >= 1, "dashboards are authoritative"
    assert doc["trip_row"]["id"] == "fx-t1"
    assert doc["expense_row"]["trip_id"] == "fx-t1"
    # F1: the fixture-fixed dashboard id survives _scrub verbatim (scrub
    # keep-list, NOT "<uuid>") — pins the v4 UUID identity law end to end.
    assert doc["dashboard_row"]["id"] == "dd000000-0000-4000-8000-0000000000d1"
    # All captured rows present in the full first snapshot.
    for key in ("expense_row", "income_row", "loan_row", "holding_row",
                "savings_row", "account_row"):
        assert doc[key] is not None, key
