"""Loopback harness for the Playwright desktop-UI end-to-end proof (Gate 4).

Boots the real native desktop app (server.desktop.app.create_app) on 127.0.0.1
against a throwaway plain-SQLite database with one seeded user, so the browser
exercises the genuine startup-secret -> login -> CSRF mutation path. Run standalone for a manual smoke (ephemeral port, prints
the URL) or via desktop_ui/e2e/web-server.mjs from `npx playwright test`.

The only harness-specific surface is the read-only /__e2e/state endpoint the
spec uses to assert audit/revision side effects in the database; it serves no
production purpose and exists only in this file.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Kept in sync with desktop_ui/e2e/activity.e2e.ts.
E2E_SECRET = "e2e-secret"
E2E_USERNAME = "e2e_activity_user"
E2E_PASSWORD = "e2e-password-1234"
E2E_DISPLAY_NAME = "E2E Activity User"

# Kept in sync with desktop_ui/e2e/import.e2e.ts: the CSV it uploads contains
# a row that is an exact canonical duplicate (_dup_key: date, normalized
# description, amount, currency) of the "Lidl test purchase" expense below, so the
# preview flags it and apply re-checks it against the ledger. Deliberately
# only two seed expenses so the user stays under forecasting's
# MIN_LABELLED_FOR_TRAINING (10) and categorization suggestions keep taking
# the deterministic KEYWORD_MAP path instead of training a classifier.
SEED_EXPENSES = (
    {"date": date(2026, 1, 10), "description": "Lidl test purchase",
     "amount": 12.50, "currency": "EUR", "amount_eur": 12.50,
     "category": "Groceries", "subcategory": "Groceries",
     "notes": "e2e duplicate-pair seed"},
    {"date": date(2026, 1, 11), "description": "E2E seed office chair",
     "amount": 45.00, "currency": "EUR", "amount_eur": 45.00,
     "category": "Other", "subcategory": "Miscellaneous",
     "notes": "e2e seed"},
)

# Kept in sync with desktop_ui/e2e/savings.e2e.ts: the savings money-flow
# needs canonical unallocated cash, so this SECOND identity gets a realized
# income row. The shared e2e_activity_user above keeps NO income —
# home.e2e.ts pins its empty-chart invariants on that.
E2E_SAVINGS_USERNAME = "e2e_savings_user"
E2E_SAVINGS_PASSWORD = "e2e-savings-password-1234"
E2E_SAVINGS_DISPLAY_NAME = "E2E Savings User"
E2E_SAVINGS_INCOME_EUR = 1000.0

# Kept in sync with desktop_ui/e2e/terms.e2e.ts: the term-deposit spec needs
# its OWN income-backed identity because savings.e2e.ts consumes €550 of the
# savings user's unallocated pool in the same server boot (alphabetical spec
# order: savings runs first) — a third user keeps the terms arithmetic
# (goal 600 → term 400 → settle → interest post) independent of which specs
# ran before it.
E2E_TERMS_USERNAME = "e2e_terms_user"
E2E_TERMS_PASSWORD = "e2e-terms-password-1234"
E2E_TERMS_DISPLAY_NAME = "E2E Terms User"
E2E_TERMS_INCOME_EUR = 1000.0

# Kept in sync with desktop_ui/e2e/income.e2e.ts (own balances, as above).
E2E_INCOME_USERNAME = "e2e_income_user"
E2E_INCOME_PASSWORD = "e2e-income-password-1234"
# Kept in sync with desktop_ui/e2e/recurring.e2e.ts, loans.e2e.ts and
# purchases.e2e.ts.
E2E_PLAN_USERNAME = "e2e_plan_user"
E2E_PLAN_PASSWORD = "e2e-plan-password-1234"
# Kept in sync with desktop_ui/e2e/savings-edits.e2e.ts.
E2E_WEALTH_USERNAME = "e2e_wealth_user"
E2E_WEALTH_PASSWORD = "e2e-wealth-password-1234"
# Kept in sync with desktop_ui/e2e/portfolio.e2e.ts.
E2E_PORTFOLIO_USERNAME = "e2e_portfolio_user"
E2E_PORTFOLIO_PASSWORD = "e2e-portfolio-password-1234"

# Kept in sync with desktop_ui/e2e/account.e2e.ts, which changes the password
# and then deletes the account.
E2E_ACCOUNT_USERNAME = "e2e_account_user"
E2E_ACCOUNT_PASSWORD = "e2e-account-password-1234"

# Kept in sync with desktop_ui/e2e/travel.e2e.ts.
E2E_TRAVEL_USERNAME = "e2e_travel_user"
E2E_TRAVEL_PASSWORD = "e2e-travel-password-1234"

# Kept in sync with desktop_ui/e2e/insights.e2e.ts.
E2E_INSIGHTS_USERNAME = "e2e_insights_user"
E2E_INSIGHTS_PASSWORD = "e2e-insights-password-1234"
E2E_COMPARE_USERNAME = "e2e_compare_user"
E2E_COMPARE_PASSWORD = "e2e-compare-password-1234"


def _configure_environment(db_dir: Path) -> None:
    """Point db/crypto at a throwaway plain-SQLite DB before they are imported.

    Mirrors tests/conftest.py: DB_PATH/BACKUP_DIR are forced (never inherited)
    and EXPENSE_TRACKER_NO_ENCRYPT=1 replaces the SQLCipher key, matching the
    launcher's isolated-smoke practice of a DB beside the state dir.
    """
    db_dir.mkdir(parents=True, exist_ok=True)
    os.environ["DB_PATH"] = str(db_dir / "e2e_expense_tracker.db")
    os.environ["BACKUP_DIR"] = str(db_dir / "backups")
    os.environ["EXPENSE_TRACKER_DATA_DIR"] = str(db_dir)
    os.environ["EXPENSE_TRACKER_NO_ENCRYPT"] = "1"
    os.environ.pop("DATABASE_URL", None)


def _seed_user() -> int:
    import db
    from auth import hash_password

    db.init_db()
    if db.username_exists(E2E_USERNAME):
        db.delete_user_account(db.get_user_by_username(E2E_USERNAME)["id"])
    user_id = int(db.create_user(E2E_USERNAME, f"{E2E_USERNAME}@example.test",
                                 hash_password(E2E_PASSWORD), E2E_DISPLAY_NAME))
    db.set_onboarding_complete(user_id)
    for row in SEED_EXPENSES:
        db.add_expense(user_id, dict(row))
    return user_id


def _seed_income_user(username: str, password: str, display_name: str,
                      income_eur: float, notes: str) -> int:
    """Income-backed harness identity: same seed recipe as _seed_user plus
    one realized income row, because savings/term movements draw on the
    canonical unallocated pool."""
    import db
    from auth import hash_password

    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user_id = int(db.create_user(
        username, f"{username}@example.test",
        hash_password(password), display_name))
    db.set_onboarding_complete(user_id)
    db.add_income(user_id, {
        "date": date(2026, 1, 15), "source": "Salary",
        "income_type": "Salary",
        "budgeted": income_eur,
        "budgeted_eur": income_eur,
        "actual": income_eur,
        "actual_eur": income_eur,
        "currency": "EUR", "notes": notes,
    })
    return user_id


def _seed_savings_user() -> int:
    """Second harness identity for desktop_ui/e2e/savings.e2e.ts."""
    return _seed_income_user(E2E_SAVINGS_USERNAME, E2E_SAVINGS_PASSWORD,
                             E2E_SAVINGS_DISPLAY_NAME, E2E_SAVINGS_INCOME_EUR,
                             "e2e savings seed")


def _seed_plan_actions_user() -> int:
    """Fourth harness identity: recurring, loan and planned purchase specs."""
    return _seed_income_user(E2E_PLAN_USERNAME, E2E_PLAN_PASSWORD,
                             "E2E Plan User", 5000.0, "e2e plan seed")


def _seed_account_user() -> int:
    """Fifth harness identity: password, category, sync and deletion spec."""
    import db
    user_id = _seed_income_user(E2E_ACCOUNT_USERNAME, E2E_ACCOUNT_PASSWORD,
                                "E2E Account User", 1000.0, "e2e account seed")
    ids = [db.add_expense(user_id, dict(row)) for row in SEED_EXPENSES]
    db.complete_pairing(db.create_pairing_device(user_id)[1], "E2E phone")
    db.add_sync_conflict(user_id, "expenses", ids[1],
                         {"description": "Chair from the phone"},
                         {"description": "E2E seed office chair"})
    return user_id


def _seed_travel_user() -> int:
    """Sixth harness identity: one hotel bill from today."""
    import db
    user_id = _seed_income_user(E2E_TRAVEL_USERNAME, E2E_TRAVEL_PASSWORD,
                                "E2E Travel User", 1000.0, "e2e travel seed")
    db.add_expense(user_id, {
        "date": date.today(), "description": "Hotel", "amount": 300.0,
        "currency": "EUR", "amount_eur": 300.0, "category": "Travel",
        "subcategory": "Hotels & Lodging"})
    return user_id


def _seed_insights_user() -> int:
    """Seventh harness identity: a salary and eight months of expenses, which
    is enough history for the forecast model."""
    import db
    user_id = _seed_income_user(E2E_INSIGHTS_USERNAME, E2E_INSIGHTS_PASSWORD,
                                "E2E Insights User", 1000.0, "e2e insights seed")
    today = date.today()
    for back in range(8):
        month = today.year * 12 + today.month - 1 - back
        for category, amount in (("Groceries", 200.0 + 10 * back), ("Travel", 80.0)):
            db.add_expense(user_id, {
                "date": date(month // 12, month % 12 + 1, 1),
                "description": category, "amount": amount, "currency": "EUR",
                "amount_eur": amount, "category": category})
    return user_id


def _seed_compare_user() -> int:
    """Eighth harness identity: EUR 280 this month, EUR 290 last month."""
    import db
    user_id = _seed_income_user(E2E_COMPARE_USERNAME, E2E_COMPARE_PASSWORD,
                                "E2E Compare User", 1000.0, "e2e compare seed")
    this_month = date.today().replace(day=1)
    for day, amount in ((this_month, 280.0), (this_month - timedelta(days=1), 290.0)):
        db.add_expense(user_id, {
            "date": day, "description": "Lidl", "amount": amount, "currency": "EUR",
            "amount_eur": amount, "category": "Groceries"})
    return user_id


def _seed_terms_user() -> int:
    """Third harness identity for desktop_ui/e2e/terms.e2e.ts (dedicated so
    the spec's zero-sum arithmetic never depends on sibling specs)."""
    return _seed_income_user(E2E_TERMS_USERNAME, E2E_TERMS_PASSWORD,
                             E2E_TERMS_DISPLAY_NAME, E2E_TERMS_INCOME_EUR,
                             "e2e terms seed")


def _register_state_probe(api, user_id: int) -> None:
    """Read-only DB probe for the e2e spec (audit/revision assertions).

    create_app mounts the SPA static files at "/", which fully matches every
    path, so a route appended after it is unreachable; the probe route is
    therefore moved in front of that catch-all mount.
    """
    import db

    @api.get("/__e2e/state")
    def state() -> dict:
        with db.get_session() as session:
            audit_rows = (session.query(db.AuditLog)
                          .filter(db.AuditLog.user_id == user_id)
                          .order_by(db.AuditLog.id.desc())
                          .limit(12).all())
            expenses = (session.query(db.Expense)
                        .filter(db.Expense.user_id == user_id).all())
            return {
                "user_id": user_id,
                "revision": db.get_data_revision(user_id),
                "audit": [
                    {
                        "id": row.id, "action": row.action,
                        "table_name": row.table_name, "record_id": row.record_id,
                        "details": (json.loads(row.details)
                                    if isinstance(row.details, str)
                                    and row.details.startswith("{") else row.details),
                    }
                    for row in audit_rows
                ],
                "expenses": [
                    {
                        "id": row.id, "description": row.description or "",
                        "amount_eur": float(row.amount_eur or 0.0),
                        "is_deleted": bool(row.is_deleted),
                    }
                    for row in expenses
                ],
            }

    api.routes.insert(0, api.routes.pop())


def _prune_stale_runs(tmp_root: Path) -> None:
    """Best-effort cleanup of run dirs left by hard-killed prior runs."""
    if not tmp_root.is_dir():
        return
    cutoff = time.time() - 3600
    for entry in tmp_root.glob("e2e_*"):
        try:
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0,
                        help="TCP port (default: an OS-assigned ephemeral port)")
    args = parser.parse_args()

    assets_root = PROJECT_ROOT / "desktop_ui" / "dist"
    if not (assets_root / "index.html").is_file():
        print("e2e server: desktop_ui/dist/index.html is missing; "
              "run `npm run build` in desktop_ui first", file=sys.stderr)
        return 2

    db_dir = PROJECT_ROOT / "data" / "_e2e_tmp" / f"e2e_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    _prune_stale_runs(db_dir.parent)
    _configure_environment(db_dir)

    import db
    import uvicorn
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore

    user_id = _seed_user()
    _seed_savings_user()
    _seed_terms_user()
    _seed_income_user(E2E_INCOME_USERNAME, E2E_INCOME_PASSWORD,
                      "E2E Income User", 1000.0, "e2e income seed")
    _seed_plan_actions_user()
    _seed_income_user(E2E_WEALTH_USERNAME, E2E_WEALTH_PASSWORD,
                      "E2E Wealth User", 5000.0, "e2e wealth seed")
    _seed_income_user(E2E_PORTFOLIO_USERNAME, E2E_PORTFOLIO_PASSWORD,
                      "E2E Portfolio User", 5000.0, "e2e portfolio seed")
    _seed_account_user()
    _seed_travel_user()
    _seed_insights_user()
    _seed_compare_user()
    application = create_app(
        session_store=DesktopSessionStore(startup_secret=E2E_SECRET),
        assets_root=assets_root,
    )
    # The DB probe stays bound to the SHARED user: activity.e2e.ts asserts its
    # audit trail; the savings spec asserts via GET payloads instead.
    _register_state_probe(application, user_id)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", args.port))
    listener.listen()
    port = listener.getsockname()[1]
    print(f"E2E desktop server on http://127.0.0.1:{port} "
          f"(user {E2E_USERNAME}, db {db_dir})", flush=True)
    try:
        uvicorn.Server(uvicorn.Config(application, host="127.0.0.1",
                                      port=port, log_level="error")
                       ).run(sockets=[listener])
    finally:
        listener.close()
        try:
            db.get_engine().dispose()
        except Exception:
            pass
        shutil.rmtree(db_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
