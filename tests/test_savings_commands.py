"""
FIN-04 regression tests: atomic zero-sum savings / term-account commands.

Pins the locked financial-model acceptances:
  * €1,000 @ 3.65% for all of January  ->  €3.10 posted interest
  * €1,000 @ 3.65%, €500 withdrawn Jan 15 -> 14×0.10 + 17×0.05 = €2.25
plus success / insufficient-funds / idempotency / rollback / delete-guard
paths for every command.
"""

from datetime import date

import pytest

import db
import services.commands as cmd
import services.finance_queries as fq
import services.purchase_commands as pc
from auth import hash_password

U = "fin04_cmd_user"
E = "fin04_cmd@example.com"

JAN1 = date(2025, 1, 1)
JAN15 = date(2025, 1, 15)
JAN31 = date(2025, 1, 31)


@pytest.fixture()
def user():
    db.init_db()
    if db.username_exists(U):
        db.delete_user_account(db.get_user_by_username(U)["id"])
    uid = db.create_user(U, E, hash_password("test1234"), "FIN-04 Tester")
    yield uid
    db.delete_user_account(uid)


def _income(uid, amount, d=JAN1, source="Salary"):
    db.add_income(uid, {
        "date": d, "source": source, "income_type": source,
        "budgeted": amount, "budgeted_eur": amount,
        "actual": amount, "actual_eur": amount, "currency": "EUR", "notes": "",
    })


def _unalloc(uid) -> float:
    return fq.unallocated_funds_eur(uid)


def _principal(uid, goal) -> float:
    df = db.get_savings(uid)
    if df.empty:
        return 0.0
    g = df[df["goal_name"] == goal]
    return round(float(g["deposited_eur"].fillna(0).sum()), 2) if not g.empty else 0.0


def _expense(uid, amount, d=JAN1):
    db.add_expense(uid, {
        "date": d, "category": "Groceries", "description": "x",
        "amount": amount, "currency": "EUR", "amount_eur": amount, "notes": "",
    })


def _loan(uid, principal, name="Car loan"):
    return db.add_loan(uid, {
        "name": name, "principal": principal, "currency": "EUR",
        "principal_eur": principal, "annual_rate": 5.0,
        "start_date": JAN1, "term_months": 48, "payment_day": 1,
        "status": "active", "notes": "",
    })


def _holding(uid, cost, symbol="VOO"):
    return db.add_holding(uid, {
        "symbol": symbol, "name": "Vanguard S&P", "quantity": 2.0,
        "currency": "EUR", "cost_total": cost, "cost_eur": cost,
        "last_price": 100.0, "last_price_date": JAN1,
    })


# ── Deposits / withdrawals vs the canonical pool ─────────────────────────────

def test_deposit_success_moves_pool_to_goal(user):
    _income(user, 1000.0)
    res = cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1,
                              interest_rate=3.65)
    assert res.changed and res.revision is not None
    assert _unalloc(user) == pytest.approx(700.0, abs=0.01)
    assert _principal(user, "G") == 300.0


def test_deposit_beyond_pool_is_rejected_without_writes(user):
    _income(user, 1000.0)
    with pytest.raises(cmd.InsufficientFunds):
        cmd.deposit_to_goal(user, "G", 2000.0)
    assert _principal(user, "G") == 0.0
    assert _unalloc(user) == pytest.approx(1000.0, abs=0.01)


def test_withdraw_success_and_overdraft_rejection(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1)
    with pytest.raises(cmd.InsufficientFunds):
        cmd.withdraw_from_goal(user, "G", 400.0)      # > principal
    assert _principal(user, "G") == 300.0
    cmd.withdraw_from_goal(user, "G", 200.0, entry_date=JAN15)
    assert _principal(user, "G") == 100.0
    assert _unalloc(user) == pytest.approx(900.0, abs=0.01)


# ── Term accounts: zero-sum open, single settlement ──────────────────────────

def test_open_term_is_zero_sum_and_debits_once(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    before = _unalloc(user)
    res = cmd.open_term_from_goal(user, "G", "CD-12", 200.0, 3.0,
                                  JAN1, date(2026, 1, 1))
    assert res.changed
    assert _unalloc(user) == pytest.approx(before, abs=0.01)      # zero-sum
    accs = db.get_savings_accounts(user)
    assert len(accs) == 1 and accs.iloc[0]["status"] == "active"
    # exactly one debit row
    df = db.get_savings(user)
    debits = df[df["deposited_eur"] < 0]
    assert len(debits) == 1 and debits.iloc[0]["deposited_eur"] == -200.0
    assert _principal(user, "G") == 300.0


def test_open_term_beyond_principal_rejected(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 100.0, entry_date=JAN1)
    with pytest.raises(cmd.InsufficientFunds):
        cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                JAN1, date(2026, 1, 1))
    assert db.get_savings_accounts(user).empty


def test_open_term_validates_dates_name_rate(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    with pytest.raises(cmd.CommandError):
        cmd.open_term_from_goal(user, "G", "", 100.0, 3.0, JAN1, date(2026, 1, 1))
    with pytest.raises(cmd.CommandError):
        cmd.open_term_from_goal(user, "G", "CD", 100.0, 3.0,
                                date(2026, 1, 1), JAN1)               # inverted
    with pytest.raises(cmd.CommandError):
        cmd.open_term_from_goal(user, "G", "CD", 100.0, 250.0,
                                JAN1, date(2026, 1, 1))               # rate


def test_settle_credits_once_books_income_once_idempotent(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    res = cmd.settle_term_account(user, acc_id, realized_interest_eur=6.15,
                                  payout_date=date(2026, 1, 1))
    assert res.changed
    # principal + interest credited exactly once each
    df = db.get_savings(user)
    credits = df[df["deposited_eur"] > 0]
    settle_credits = credits[credits["deposited_eur"].isin([200.0, 6.15])]
    assert len(settle_credits) == 2
    # 500 deposited - 200 locked + 200 returned + 6.15 interest
    assert _principal(user, "G") == pytest.approx(506.15, abs=0.01)
    incomes = db.get_income(user)
    ti = incomes[incomes["source"] == "Term interest"]
    assert len(ti) == 1 and ti.iloc[0]["actual_eur"] == 6.15
    accs = db.get_savings_accounts(user)
    assert accs.iloc[0]["status"] == "closed"
    # idempotent retry: no duplicates
    res2 = cmd.settle_term_account(user, acc_id, realized_interest_eur=6.15)
    assert res2.changed is False
    assert len(db.get_income(user)[db.get_income(user)["source"] == "Term interest"]) == 1
    assert _principal(user, "G") == pytest.approx(506.15, abs=0.01)


def test_settle_rolls_back_on_injected_failure(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    import db as db_mod
    orig = db_mod.log_audit
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        if calls["n"] >= 1:
            raise RuntimeError("injected audit failure")
    db_mod.log_audit = boom
    try:
        with pytest.raises(RuntimeError):
            cmd.settle_term_account(user, acc_id, realized_interest_eur=6.15)
    finally:
        db_mod.log_audit = orig
    # nothing settled: account still active, no credit/income rows
    accs = db.get_savings_accounts(user)
    assert accs.iloc[0]["status"] == "active"
    assert _principal(user, "G") == 300.0
    assert db.get_income(user)[db.get_income(user)["source"] == "Term interest"].empty


# ── Locked acceptance: daily accrual, monthly payout ─────────────────────────

def test_monthly_interest_acceptance_full_january(user):
    """€1,000 @ 3.65% for all of January -> €3.10 posted once; rerun no-op."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    res = cmd.post_monthly_interest(user, asof=JAN31)
    assert res.changed
    assert len(res.affected_ids) == 1
    incomes = db.get_income(user)
    si = incomes[incomes["source"] == "Savings interest"]
    assert len(si) == 1 and float(si.iloc[0]["actual_eur"]) == pytest.approx(3.10, abs=0.005)
    assert _principal(user, "G") == pytest.approx(1003.10, abs=0.01)
    # rerun is a no-op (idempotent)
    res2 = cmd.post_monthly_interest(user, asof=JAN31)
    assert res2.changed is False
    incomes = db.get_income(user)
    assert len(incomes[incomes["source"] == "Savings interest"]) == 1


def test_monthly_interest_acceptance_mid_month_withdrawal(user):
    """€1,000 @ 3.65%, €500 withdrawn Jan 15 -> 14×0.10 + 17×0.05 = €2.25."""
    _income(user, 2000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    cmd.withdraw_from_goal(user, "G", 500.0, entry_date=JAN15)
    cmd.post_monthly_interest(user, asof=JAN31)
    incomes = db.get_income(user)
    si = incomes[incomes["source"] == "Savings interest"]
    assert len(si) == 1
    assert float(si.iloc[0]["actual_eur"]) == pytest.approx(2.25, abs=0.005)


def test_monthly_interest_two_users_same_goal_name_no_collision(user):
    """Two users with the same goal name must post interest independently —
    the idempotency marker is user-scoped, so a global unique index can
    never make user B's whole month fail because user A posted first."""
    u2_name, u2_email = f"{U}_2", "fin04_cmd_2@example.com"
    if db.username_exists(u2_name):
        db.delete_user_account(db.get_user_by_username(u2_name)["id"])
    uid2 = db.create_user(u2_name, u2_email, hash_password("test1234"),
                          "FIN-04 Second")
    try:
        _income(user, 1000.0)
        _income(uid2, 2000.0)
        cmd.deposit_to_goal(user, "Vacation", 1000.0, entry_date=JAN1,
                            interest_rate=3.65)
        cmd.deposit_to_goal(uid2, "Vacation", 2000.0, entry_date=JAN1,
                            interest_rate=3.65)
        res_a = cmd.post_monthly_interest(user, asof=JAN31)
        assert res_a.changed
        res_b = cmd.post_monthly_interest(uid2, asof=JAN31)   # must not collide
        assert res_b.changed
        ia = db.get_income(user)
        sa = ia[ia["source"] == "Savings interest"]
        assert len(sa) == 1
        assert float(sa.iloc[0]["actual_eur"]) == pytest.approx(3.10, abs=0.005)
        ib = db.get_income(uid2)
        sb = ib[ib["source"] == "Savings interest"]
        assert len(sb) == 1
        assert float(sb.iloc[0]["actual_eur"]) == pytest.approx(6.20, abs=0.005)
        assert _principal(user, "Vacation") == pytest.approx(1003.10, abs=0.01)
        assert _principal(uid2, "Vacation") == pytest.approx(2006.20, abs=0.01)
        # reruns stay idempotent per user
        assert cmd.post_monthly_interest(user, asof=JAN31).changed is False
        assert cmd.post_monthly_interest(uid2, asof=JAN31).changed is False
    finally:
        db.delete_user_account(uid2)


def test_posted_interest_is_spendable_principal(user):
    """After posting, the credited interest counts toward withdrawable principal."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    cmd.post_monthly_interest(user, asof=JAN31)
    cmd.withdraw_from_goal(user, "G", 1003.10, entry_date=date(2025, 2, 1))
    assert _principal(user, "G") == pytest.approx(0.0, abs=0.01)


# ── Deletion guards: settle-or-block ─────────────────────────────────────────

def test_delete_goal_blocked_while_nonempty(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1)
    with pytest.raises(cmd.CommandError):
        cmd.soft_delete_goal_checked(user, "G")
    # empty goal deletes fine
    cmd.withdraw_from_goal(user, "G", 300.0, entry_date=JAN15)
    res = cmd.soft_delete_goal_checked(user, "G")
    assert res.changed


def test_delete_goal_blocked_with_active_terms(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0, JAN1, date(2026, 1, 1))
    cmd.withdraw_from_goal(user, "G", 300.0, entry_date=JAN15)   # principal 0
    with pytest.raises(cmd.CommandError):
        cmd.soft_delete_goal_checked(user, "G")                  # active term


def test_delete_account_blocked_active_allowed_closed(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    with pytest.raises(cmd.CommandError):
        cmd.soft_delete_account_checked(user, acc_id)
    cmd.settle_term_account(user, acc_id, realized_interest_eur=0.0)
    res = cmd.soft_delete_account_checked(user, acc_id)
    assert res.changed


# ── Soft-deleted loans/holdings must not distort the funds gate ───────────────
#
# The in-transaction unallocated pool must match the canonical invariant reader
# (db.get_loans / db.get_holdings exclude soft-deleted rows). Otherwise a
# deleted loan still counts as financing inflow (phantom money the gate will
# spend) and a deleted holding still counts as allocation (money the gate
# wrongly refuses to spend).

def test_deleted_loan_does_not_fund_deposits(user):
    _income(user, 5100.0)
    _expense(user, 5100.0)
    loan_id = _loan(user, 5000.0)
    assert _unalloc(user) == pytest.approx(5000.0, abs=0.01)
    db.delete_loan(user, loan_id)
    assert _unalloc(user) == pytest.approx(0.0, abs=0.01)   # canonical: empty
    with pytest.raises(cmd.InsufficientFunds):
        cmd.deposit_to_goal(user, "Phantom", 3000.0)
    assert _principal(user, "Phantom") == 0.0


def test_deleted_holding_releases_its_allocation_for_deposits(user):
    _income(user, 4000.0)
    _expense(user, 1000.0)
    h_id = _holding(user, 3000.0)
    assert _unalloc(user) == pytest.approx(0.0, abs=0.01)
    db.delete_holding(user, h_id)
    assert _unalloc(user) == pytest.approx(3000.0, abs=0.01)  # cost released
    res = cmd.deposit_to_goal(user, "G", 3000.0)
    assert res.changed
    assert _principal(user, "G") == 3000.0
    assert _unalloc(user) == pytest.approx(0.0, abs=0.01)


# ── E4 (R3): row-level money-safety guards for system-leg rows ────────────────
#
# The savings page's row editor ("Edit entry" dialog) and "Move to trash"
# operate on ONE Savings row at a time. Rows that are a leg of another money
# flow ("system legs") must be REJECTED there:
#   * deleting a term-open debit releases the allocation while the term
#     account still holds the money (unallocated inflates -> withdrawable);
#   * deleting a posted-interest credit leaves its income twin live, inflates
#     the unallocated pool by the interest and burns the accrual-marker month;
#   * deleting a wishlist buy debit or a term settlement credit breaks the
#     paired ledger the owning flow (buy/refund/settle) still tracks.
# Ordinary manual rows must keep working exactly as before.


def _row(uid, row_id):
    """Active (non-deleted) savings row by id, or None."""
    df = db.get_savings(uid)
    if df.empty:
        return None
    m = df[df["id"] == row_id]
    return None if m.empty else m.iloc[0]


def _wishlist_debit(uid, name="Laptop", price=250.0):
    """Buy one wishlist item funded from goal 'G' via the real buy command;
    return the item id."""
    df = db.get_savings(uid)
    ref = str(df[df["goal_name"] == "G"].sort_values("date").iloc[0]["id"])
    item = db.add_big_purchase(uid, {
        "name": name, "category": "Other", "price": price,
        "currency": "EUR", "price_eur": price, "usage_hours": 20.0,
        "importance": 4, "status": "wishlist",
        "funding_source": "savings_goal", "funding_goal_ref": ref, "notes": "",
    })
    assert pc.buy_wishlist_item(uid, item, entry_date=JAN15).changed
    return item


def test_row_delete_rejects_term_open_debit_and_settlement_credit(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    df = db.get_savings(user)
    debit = df[df["deposited_eur"] < 0].iloc[0]
    unalloc_before = _unalloc(user)

    with pytest.raises(cmd.CommandError, match="term deposit"):
        cmd.soft_delete_savings_row_checked(user, str(debit["id"]))
    # allocation NOT released: unallocated pool and principal unchanged
    assert _unalloc(user) == pytest.approx(unalloc_before, abs=0.01)
    assert _principal(user, "G") == 300.0
    assert _row(user, str(debit["id"])) is not None

    # settlement credits (term-settle:* refs) are owned by the settle flow
    cmd.settle_term_account(user, acc_id, realized_interest_eur=6.15,
                            payout_date=date(2026, 1, 1))
    df = db.get_savings(user)
    settle_credits = df[df["settlement_ref"].fillna("").str.startswith(
        "term-settle:")]
    assert len(settle_credits) == 2
    for _, cr in settle_credits.iterrows():
        with pytest.raises(cmd.CommandError, match="term settlement"):
            cmd.soft_delete_savings_row_checked(user, str(cr["id"]))
        assert _row(user, str(cr["id"])) is not None
    assert _principal(user, "G") == pytest.approx(506.15, abs=0.01)


def test_row_delete_rejects_posted_interest_credit(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    res = cmd.post_monthly_interest(user, asof=JAN31)
    assert res.changed
    df = db.get_savings(user)
    credit = df[df["accrual_key"].notna()].iloc[0]

    with pytest.raises(cmd.CommandError, match="interest posting"):
        cmd.soft_delete_savings_row_checked(user, str(credit["id"]))
    # income twin stays live, principal intact, marker month still blocked
    assert _row(user, str(credit["id"])) is not None
    assert _principal(user, "G") == pytest.approx(1003.10, abs=0.01)
    incomes = db.get_income(user)
    assert len(incomes[incomes["source"] == "Savings interest"]) == 1
    assert cmd.post_monthly_interest(user, asof=JAN31).changed is False


def test_row_delete_rejects_wishlist_buy_debit(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1)
    _wishlist_debit(user)
    df = db.get_savings(user)
    debit = df[df["settlement_ref"].fillna("").str.startswith(
        "wishlist-buy:")].iloc[0]

    with pytest.raises(cmd.CommandError, match="wishlist"):
        cmd.soft_delete_savings_row_checked(user, str(debit["id"]))
    assert _row(user, str(debit["id"])) is not None
    assert _principal(user, "G") == pytest.approx(50.0, abs=0.01)


def test_row_delete_allows_ordinary_rows(user):
    _income(user, 1000.0)
    dep_id = cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1
                                 ).affected_ids[0]
    out = cmd.soft_delete_savings_row_checked(user, dep_id)
    assert out.changed and out.affected_ids == (dep_id,)
    assert _row(user, dep_id) is None                        # gone from active
    trashed = db.get_savings(user, include_deleted=True)
    assert bool(trashed[trashed["id"] == dep_id].iloc[0]["is_deleted"]) is True
    # unknown id: no-op, like the other checked deletions
    assert cmd.soft_delete_savings_row_checked(user, "no-such-id"
                                               ).changed is False


def test_row_edit_rejects_amount_changes_on_system_legs(user):
    _income(user, 2000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1, interest_rate=3.65)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    cmd.post_monthly_interest(user, asof=JAN31)
    _wishlist_debit(user)
    cmd.settle_term_account(user, acc_id, realized_interest_eur=0.0,
                            payout_date=date(2026, 1, 1))
    df = db.get_savings(user)
    term_debit = df[df["notes"].fillna("").str.startswith("Term opened:"
                                                         )].iloc[0]
    interest = df[df["accrual_key"].notna()].iloc[0]
    wishlist = df[df["settlement_ref"].fillna("").str.startswith(
        "wishlist-buy:")].iloc[0]
    settle_credit = df[df["settlement_ref"].fillna("")
                       == f"term-settle:{acc_id}:p"].iloc[0]
    originals = {rid: float(df[df["id"] == rid].iloc[0]["deposited_eur"])
                 for rid in (str(term_debit["id"]), str(interest["id"]),
                             str(wishlist["id"]), str(settle_credit["id"]))}

    for rid in originals:
        with pytest.raises(cmd.CommandError):
            cmd.update_savings_row_checked(user, rid, {"deposited": -1.0,
                                                       "deposited_eur": -1.0})
        # the amount is untouched after the rejection
        assert float(_row(user, rid)["deposited_eur"]) == originals[rid]

    # submitting the SAME amount (plus harmless fields) must NOT trip the guard
    res = cmd.update_savings_row_checked(
        user, str(interest["id"]),
        {"deposited": float(interest["deposited"]),
         "deposited_eur": float(interest["deposited_eur"]),
         "notes": "harmless note edit"})
    assert res.changed
    assert str(_row(user, str(interest["id"]))["notes"]) == "harmless note edit"
    assert float(_row(user, str(interest["id"]))["deposited_eur"]) \
        == originals[str(interest["id"])]


def test_row_edit_allows_ordinary_rows(user):
    _income(user, 1000.0)
    dep_id = cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1
                                 ).affected_ids[0]
    res = cmd.update_savings_row_checked(user, dep_id,
                                         {"notes": "edited",
                                          "target_eur": 500.0})
    assert res.changed
    row = _row(user, dep_id)
    assert str(row["notes"]) == "edited" and float(row["target_eur"]) == 500.0
    # ordinary rows keep the page's existing semantics: amounts stay editable
    assert cmd.update_savings_row_checked(
        user, dep_id, {"deposited": 250.0, "deposited_eur": 250.0}).changed
    assert float(_row(user, dep_id)["deposited_eur"]) == 250.0
    # ... and so do dates and rates (display/accrual config of a user row)
    assert cmd.update_savings_row_checked(
        user, dep_id, {"date": date(2025, 2, 1), "interest_rate": 4.0}).changed
    row = _row(user, dep_id)
    assert str(row["date"])[:10] == "2025-02-01"
    assert float(row["interest_rate"]) == 4.0


# ── E4 rework (Required R1/R2/R3 + opening-snapshot arm) ──────────────────────

def test_row_edit_cannot_erase_term_open_notes_fragment(user):
    """R1: term-open debits are classified by their notes fragment — editing
    the note must not be able to drop the row out of the guard."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                            JAN1, date(2026, 1, 1))
    df = db.get_savings(user)
    debit = df[df["deposited_eur"] < 0].iloc[0]
    rid = str(debit["id"])

    with pytest.raises(cmd.CommandError, match="note"):
        cmd.update_savings_row_checked(user, rid, {"notes": "innocent note"})
    assert str(_row(user, rid)["notes"]) == str(debit["notes"])
    # resubmitting the identical note stays a harmless no-op
    assert cmd.update_savings_row_checked(
        user, rid, {"notes": str(debit["notes"])}).changed is False
    # and the row is still classified: trash stays blocked
    with pytest.raises(cmd.CommandError, match="term deposit"):
        cmd.soft_delete_savings_row_checked(user, rid)


def test_row_edit_rejects_marker_column_edits_on_system_legs(user):
    """R1b: the marker columns (accrual_key/settlement_ref) of a system leg
    must not be strippable through the setattr-any-attr editor path."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    cmd.post_monthly_interest(user, asof=JAN31)
    df = db.get_savings(user)
    credit = df[df["accrual_key"].notna()].iloc[0]
    rid = str(credit["id"])
    marker = str(credit["accrual_key"])

    with pytest.raises(cmd.CommandError, match="marker"):
        cmd.update_savings_row_checked(user, rid, {"accrual_key": None})
    with pytest.raises(cmd.CommandError, match="marker"):
        cmd.update_savings_row_checked(
            user, rid, {"accrual_key": "savings-interest:forged"})
    assert str(_row(user, rid)["accrual_key"]) == marker
    # resubmitting the identical marker is a harmless no-op (popped)
    assert cmd.update_savings_row_checked(
        user, rid, {"accrual_key": marker}).changed is False


def test_row_edit_rejects_date_and_rate_changes_on_system_legs(user):
    """R2: a credit's date feeds goal_balance_timeline / posted_val
    (backdating inflates next month's due) and its rate is the in-flight
    accrual configuration — neither may be edited on a system leg."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 1000.0, entry_date=JAN1, interest_rate=3.65)
    cmd.post_monthly_interest(user, asof=JAN31)
    df = db.get_savings(user)
    credit = df[df["accrual_key"].notna()].iloc[0]
    rid = str(credit["id"])
    stored_date = df[df["id"] == rid].iloc[0]["date"]

    with pytest.raises(cmd.CommandError, match="date"):
        cmd.update_savings_row_checked(user, rid, {"date": JAN1})    # backdate
    with pytest.raises(cmd.CommandError, match="interest rate"):
        cmd.update_savings_row_checked(user, rid, {"interest_rate": 0.0})
    row = _row(user, rid)
    assert str(row["date"])[:10] == "2025-01-31"
    assert float(row["interest_rate"]) == 3.65
    # resubmitting the stored values passes (dialog round-trip)
    assert cmd.update_savings_row_checked(
        user, rid, {"date": stored_date, "interest_rate": 3.65}
    ).changed is False


def test_restore_rejects_refund_tombstoned_wishlist_debit(user):
    """R3: refund soft-deletes the funding debit and tombstones its
    settlement_ref — restoring that leg from the trash would double-count it."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1)
    item = _wishlist_debit(user)
    assert pc.refund_wishlist_item(user, item).changed
    trashed = db.get_savings(user, include_deleted=True)
    debit = trashed[trashed["settlement_ref"].fillna("").str.startswith(
        "wishlist-buy:")]
    assert len(debit) == 1
    assert bool(debit.iloc[0]["is_deleted"]) is True

    with pytest.raises(cmd.CommandError, match="wishlist"):
        cmd.restore_savings_row_checked(user, str(debit.iloc[0]["id"]))
    still = db.get_savings(user, include_deleted=True)
    assert bool(still[still["id"] == debit.iloc[0]["id"]].iloc[0][
        "is_deleted"]) is True


def test_restore_allows_ordinary_trashed_rows(user):
    _income(user, 1000.0)
    dep_id = cmd.deposit_to_goal(user, "G", 300.0, entry_date=JAN1
                                 ).affected_ids[0]
    assert cmd.soft_delete_savings_row_checked(user, dep_id).changed
    assert _row(user, dep_id) is None
    res = cmd.restore_savings_row_checked(user, dep_id)
    assert res.changed and res.affected_ids == (dep_id,)
    assert _row(user, dep_id) is not None
    assert cmd.restore_savings_row_checked(user, "no-such-id").changed is False


# ── E4 follow-up: term-ACCOUNT restore guard (trash expander) ────────────────
#
# The trash's account restore must mirror FIN-04's delete guard: only an
# account that holds no locked value (settled/closed, or ~zero amount) AND
# whose goal still exists may leave the trash. An ACTIVE account with value
# in the trash has its money sitting as spendable goal principal (the term
# allocation no longer counts it) — resurrecting it would re-lock money the
# goal may already have paid out; restoring into a deleted goal would orphan
# the locked value under a ledger that no longer exists.


def _acc(uid, acc_id):
    """Account row (any deletion state) by id, or None."""
    df = db.get_savings_accounts(uid, include_deleted=True)
    if df.empty:
        return None
    m = df[df["id"] == acc_id]
    return None if m.empty else m.iloc[0]


def test_restore_account_rejects_active_with_value(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    # unguarded path (raw db api) put an active-with-value account in the trash
    assert db.soft_delete_savings_account(user, acc_id)
    with pytest.raises(cmd.CommandError, match="active term"):
        cmd.restore_savings_account_checked(user, acc_id)
    assert bool(_acc(user, acc_id)["is_deleted"]) is True


def test_restore_account_rejects_deleted_goal(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    cmd.settle_term_account(user, acc_id, realized_interest_eur=0.0)
    cmd.withdraw_from_goal(user, "G", 500.0, entry_date=JAN15)     # principal 0
    assert cmd.soft_delete_goal_checked(user, "G").changed         # goal gone
    assert cmd.soft_delete_account_checked(user, acc_id).changed   # closed: ok
    with pytest.raises(cmd.CommandError, match="goal"):
        cmd.restore_savings_account_checked(user, acc_id)
    assert bool(_acc(user, acc_id)["is_deleted"]) is True


def test_restore_account_allows_trashed_closed_account(user):
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    cmd.settle_term_account(user, acc_id, realized_interest_eur=5.0)
    assert cmd.soft_delete_account_checked(user, acc_id).changed
    assert bool(_acc(user, acc_id)["is_deleted"]) is True
    before = db.get_data_revision(user)
    res = cmd.restore_savings_account_checked(user, acc_id)
    assert res.changed and res.affected_ids == (acc_id,)
    assert res.revision is not None and res.revision > before
    assert db.get_data_revision(user) == res.revision
    assert bool(_acc(user, acc_id)["is_deleted"]) is False
    audit = db.get_audit_log(user, limit=10)
    top = audit.iloc[0]
    assert str(top["action"]) == "RESTORE"
    assert str(top["table_name"]) == "savings_accounts"
    assert str(top["record_id"]) == str(acc_id)
    # idempotent retry: already out of the trash -> no-op, no revision bump
    retry = cmd.restore_savings_account_checked(user, acc_id)
    assert retry.changed is False and retry.revision is None


def test_restore_account_unknown_id(user):
    assert cmd.restore_savings_account_checked(
        user, "no-such-id").changed is False


def test_opening_snapshot_term_allocation_delete_rejected(user):
    """Opening-snapshot term allocations carry no marker and no id fragment —
    they classify via the 'Opening term allocation:' notes prefix."""
    res = cmd.create_opening_snapshot(user, {
        "idempotency_key": "e4-opening-key",
        "as_of": JAN1,
        "unallocated_cash_eur": 0,
        "savings_goals": [{"name": "OpenGoal", "liquid_balance_eur": 1000.0,
                           "target_eur": 5000.0, "interest_rate_pct": 3.65}],
        "term_deposits": [{"goal_name": "OpenGoal", "name": "CD-Open",
                           "amount_eur": 400.0, "annual_rate_pct": 3.0,
                           "start_date": JAN1,
                           "maturity_date": date(2026, 1, 1)}],
        "loans": [], "holdings": [],
    })
    assert res.changed
    df = db.get_savings(user)
    alloc = df[df["notes"].fillna("").str.startswith(
        "Opening term allocation:")]
    assert len(alloc) == 1
    rid = str(alloc.iloc[0]["id"])

    with pytest.raises(cmd.CommandError, match="term deposit"):
        cmd.soft_delete_savings_row_checked(user, rid)
    assert _row(user, rid) is not None
    # same notes-classified term class: amount and identifying notes locked
    with pytest.raises(cmd.CommandError):
        cmd.update_savings_row_checked(user, rid, {"deposited_eur": -1.0})
    with pytest.raises(cmd.CommandError, match="note"):
        cmd.update_savings_row_checked(user, rid, {"notes": "not an allocation"})


def test_crafted_notes_negative_row_is_conservatively_guarded(user):
    """FALSE-POSITIVE PIN (E4 rework decision): a user-CRAFTED withdrawal
    whose notes end in a live account-id fragment classifies as a term
    allocation debit and is rejected — DELIBERATE. The classifier cannot tell
    crafted notes from the real writer (open_term_from_goal), and weakening
    it (e.g. requiring the account amount to match) would let REAL debits
    escape after an account edit; an accidental collision needs 8 hex chars
    matching a live UUID prefix — practically impossible. Accepted cost: the
    crafted row cannot be trashed or re-noted while the referenced account
    exists (even a trashed one keeps the guard — correct for real debits);
    the guard is reject-only, so nothing is destroyed."""
    _income(user, 1000.0)
    cmd.deposit_to_goal(user, "G", 500.0, entry_date=JAN1)
    acc_id = cmd.open_term_from_goal(user, "G", "CD", 200.0, 3.0,
                                     JAN1, date(2026, 1, 1)).affected_ids[0]
    cmd.withdraw_from_goal(user, "G", 50.0, entry_date=JAN15,
                           notes=f"looks normal ({acc_id[:8]})")
    df = db.get_savings(user)
    crafted = df[(df["deposited_eur"] < 0)
                 & (df["notes"].fillna("").str.startswith("looks normal"))
                 ].iloc[0]
    with pytest.raises(cmd.CommandError, match="term deposit"):
        cmd.soft_delete_savings_row_checked(user, str(crafted["id"]))
    assert _row(user, str(crafted["id"])) is not None
    # ... and fix #1 means the note cannot be edited to erase the fragment
    with pytest.raises(cmd.CommandError, match="note"):
        cmd.update_savings_row_checked(user, str(crafted["id"]),
                                       {"notes": "honest withdrawal"})
