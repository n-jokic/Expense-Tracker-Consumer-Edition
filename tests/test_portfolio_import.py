from datetime import date

import pytest

import db
from auth import hash_password
from services.commands import CommandError
from services.finance_queries import unallocated_funds_eur
from services.portfolio_import import (
    commit_portfolio_import, file_batch_id, parse_generic_csv, parse_ibkr_csv,
    preview_portfolio_csv, row_dedupe_key,
)


def _make_import_user(name: str, email: str):
    db.init_db()
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, email,
                         hash_password("test1234"), "Portfolio Import")
    db.add_income(uid, {
        "date": date(2026, 1, 1), "source": "Opening cash",
        "income_type": "Other", "actual": 1000.0, "actual_eur": 1000.0,
        "budgeted": 1000.0, "budgeted_eur": 1000.0, "currency": "EUR",
    })
    return uid


@pytest.fixture()
def user():
    uid = _make_import_user("portfolio_import_user", "portfolio-import@example.com")
    yield uid
    db.delete_user_account(uid)


@pytest.fixture()
def second_user():
    uid = _make_import_user("portfolio_import_user_b", "portfolio-import-b@example.com")
    yield uid
    db.delete_user_account(uid)


def test_generic_parser_accepts_and_rejects_rows():
    rows = parse_generic_csv(
        "trade_date,side,symbol,quantity,price,currency,fees\n"
        "2026-01-02,buy,VWCE,2,100,EUR,1\n"
        "2026-01-03,hold,VWCE,2,100,EUR,0\n"
        "2026-01-04,sell,VWCE,0,100,EUR,0\n")
    assert rows[0].error is None and rows[0].data["quantity"] == 2.0
    assert "side" in rows[1].error
    assert "quantity" in rows[2].error


def test_ibkr_section_parser_maps_trades_and_reports_other_sections():
    csv_text = (
        "Statement,Header,Field\n"
        "Trades,Header,Date/Time,Symbol,Quantity,T. Price,Currency,Comm/Fee,Taxes,Trade ID,Buy/Sell\n"
        "Trades,Data,2026-01-02, AAPL,-2,100,EUR,-1,0,T1,SLD\n"
        "Cash,Data,2026-01-02,USD,0,0,USD,0,0,,\n")
    rows = parse_ibkr_csv(csv_text)
    assert rows[1].data["symbol"] == "AAPL"
    assert rows[1].data["side"] == "sell"
    assert rows[1].data["quantity"] == 2.0
    assert rows[1].data["fees"] == 1.0
    assert rows[1].data["external_id"] == "T1"
    assert rows[0].unsupported and rows[-1].unsupported


def test_ids_are_deterministic_and_external_id_dedupes():
    source = "trade_date,side,symbol,quantity,price,currency\n2026-01-02,buy,AAPL,1,2,USD\n"
    assert file_batch_id(source) == file_batch_id(source.encode())
    a = {"external_id": "T-1", "broker": "IBKR", "account_ref": "Main"}
    b = {"external_id": " t-1 ", "broker": "ibkr", "account_ref": "main"}
    assert row_dedupe_key(a) == row_dedupe_key(b)


def test_preview_is_read_only_and_returns_counts():
    result = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency\n2026-01-02,buy,AAPL,1,2,EUR\n")
    assert result.counts == {"accepted": 1, "rejected": 0,
                             "unsupported": 0, "duplicates": 0}
    # Preview only parses; it never calls the transaction command or database.


def test_preview_rejects_missing_headers_and_unsafe_fx_defaults():
    missing = preview_portfolio_csv("trade_date,side\n2026-01-02,buy\n")
    assert missing.counts["rejected"] == 1
    usd = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency\n"
        "2026-01-02,buy,AAPL,1,100,USD\n")
    assert "fx_rate" in usd.rejected[0].error


def test_preview_classifies_duplicate_and_conflicting_external_ids():
    header = ("trade_date,side,symbol,quantity,price,currency,external_id\n")
    duplicate = preview_portfolio_csv(
        header + "2026-01-02,buy,AAPL,1,100,EUR,T1\n"
        "2026-01-02,buy,AAPL,1,100,EUR,T1\n")
    assert duplicate.counts["accepted"] == 1
    assert duplicate.counts["duplicates"] == 1
    conflict = preview_portfolio_csv(
        header + "2026-01-02,buy,AAPL,1,100,EUR,T1\n"
        "2026-01-02,buy,AAPL,2,100,EUR,T1\n")
    assert conflict.counts["rejected"] == 1


def test_atomic_commit_preserves_fifo_cash_and_same_day_execution_identity(user):
    preview = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,fees,tax,external_id\n"
        "2026-01-01,buy,AAA,10,10,EUR,2,0,B1\n"
        "2026-02-01,sell,AAA,2,12,EUR,1,2,S1\n"
        "2026-02-01,sell,AAA,2,12,EUR,0,0,S2\n")
    result = commit_portfolio_import(user, preview)

    assert result.changed
    assert len(db.get_portfolio_transactions(user)) == 3
    holding = db.get_holdings(user).iloc[0]
    assert holding["quantity"] == pytest.approx(6)
    assert holding["cost_eur"] == pytest.approx(61.2)
    assert unallocated_funds_eur(user) == pytest.approx(943)

    retry = commit_portfolio_import(user, preview)
    assert not retry.changed
    assert len(db.get_portfolio_transactions(user)) == 3
    assert unallocated_funds_eur(user) == pytest.approx(943)


def test_failed_batch_rolls_back_every_row(user):
    preview = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,external_id\n"
        "2026-01-01,buy,AAA,1,10,EUR,B1\n"
        "2026-01-02,sell,BBB,1,10,EUR,S1\n")
    with pytest.raises(CommandError, match="no open BBB"):
        commit_portfolio_import(user, preview)
    assert db.get_portfolio_transactions(user).empty
    assert db.get_holdings(user).empty
    assert unallocated_funds_eur(user) == pytest.approx(1000)


def test_existing_execution_id_with_changed_values_is_a_conflict(user):
    first = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,external_id\n"
        "2026-01-01,buy,AAA,1,10,EUR,T1\n")
    commit_portfolio_import(user, first)
    changed = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,external_id\n"
        "2026-01-01,buy,AAA,2,10,EUR,T1\n")
    with pytest.raises(CommandError, match="conflicts"):
        commit_portfolio_import(user, changed)
    assert db.get_holdings(user).iloc[0]["quantity"] == pytest.approx(1)


def test_external_id_case_only_change_dedupes_cash_and_transaction(user):
    first = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,external_id\n"
        "2026-01-01,buy,AAA,1,10,EUR,T1\n")
    assert commit_portfolio_import(user, first).changed

    retry = preview_portfolio_csv(
        "trade_date,side,symbol,quantity,price,currency,external_id\n"
        "2026-01-01,buy,AAA,1,10,EUR,t1\n")
    result = commit_portfolio_import(user, retry)

    assert result.changed is False
    assert len(db.get_portfolio_transactions(user)) == 1
    assert db.get_holdings(user).iloc[0]["quantity"] == pytest.approx(1)
    assert unallocated_funds_eur(user) == pytest.approx(990)


def _imported_settlement_refs(uid):
    income = db.get_income(uid)
    return sorted(str(ref) for ref in income["settlement_ref"].dropna()
                  if str(ref).startswith("portfolio-import:"))


def test_identical_imports_by_two_users_get_independent_user_scoped_settlement_refs(
        user, second_user):
    # Same broker rows imported by two different accounts: uq_income_settlement_ref
    # is a GLOBAL unique index, so the sell marker must carry the user id (E1 class).
    csv_text = (
        "trade_date,side,symbol,quantity,price,currency,fees,tax,external_id\n"
        "2026-01-01,buy,AAA,10,10,EUR,0,0,B1\n"
        "2026-02-01,sell,AAA,4,12,EUR,0,0,S1\n")
    preview = preview_portfolio_csv(csv_text)

    first = commit_portfolio_import(user, preview)
    second = commit_portfolio_import(second_user, preview)

    assert first.changed and second.changed
    assert len(db.get_portfolio_transactions(user)) == 2
    assert len(db.get_portfolio_transactions(second_user)) == 2

    refs_a = _imported_settlement_refs(user)
    refs_b = _imported_settlement_refs(second_user)
    assert len(refs_a) == 1 and len(refs_b) == 1
    # Marker format is user-scoped: "portfolio-import:{user_id}:{key}".
    assert refs_a[0].startswith(f"portfolio-import:{user}:")
    assert refs_b[0].startswith(f"portfolio-import:{second_user}:")
    assert refs_a != refs_b

    # Each user's cash reflects only their own rows.
    assert unallocated_funds_eur(user) == pytest.approx(948)
    assert unallocated_funds_eur(second_user) == pytest.approx(948)
