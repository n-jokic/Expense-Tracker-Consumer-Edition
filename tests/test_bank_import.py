"""
Tests for bank statement parsing, categorisation, currency handling, and the
save path: the EUR value must be recalculated from the EDITED
amount/currency (never a stale pre-editor amount_eur), NaN rows must be
rejected, rows duplicated within a single upload must be deduped, and
empty-but-present currency columns must normalise to "" (never NaN).
"""

from datetime import date
import math

import pandas as pd
import pytest

from services import bank_import_commands
from services.bank_import_commands import (
    ImportFileInvalid, apply_bank_import, detect_bank_format, normalize_bank_csv, categorize_expense,
    KEYWORD_MAP,
    _clean_currency, _to_eur_amount, _to_numeric_locale,
)
from pdf_import import _parse_amount_token
from db import (
    init_db, create_user, delete_user_account, get_expenses,
    save_settings, username_exists, get_user_by_username,
)
from auth import hash_password


# ── Format detection & normalization ──────────────────────────────────────────

def test_detect_revolut():
    df = pd.DataFrame({"Started Date": ["2025-01-01"], "Description": ["Lidl"], "Amount": [-10]})
    assert detect_bank_format(df) == "revolut"


def test_detect_n26():
    df = pd.DataFrame({"Date": ["2025-01-01"], "Payee": ["Lidl"], "Amount (EUR)": [-10]})
    assert detect_bank_format(df) == "n26"


def test_detect_wise():
    df = pd.DataFrame({"Date": ["2025-01-01"], "Description": ["x"],
                       "Source amount (after fees)": [-10], "Source currency": ["EUR"]})
    assert detect_bank_format(df) == "wise"


def test_detect_generic():
    df = pd.DataFrame({"A": [1], "B": [2], "C": [3]})
    assert detect_bank_format(df) == "generic"


def test_normalize_revolut():
    df = pd.DataFrame({
        "Started Date": ["2025-01-15"], "Description": ["Lidl shop"],
        "Amount": ["-23.50"], "Currency": ["EUR"],
    })
    out = normalize_bank_csv(df, "revolut")
    assert list(out.columns) == ["date", "description", "amount", "currency"]
    assert out.iloc[0]["amount"] == -23.50
    assert out.iloc[0]["currency"] == "EUR"


def test_normalize_generic_drops_invalid_rows():
    df = pd.DataFrame({
        "Date": ["2025-01-15", "not-a-date"],
        "Description": ["ok", "bad"],
        "Amount": ["-5", "-6"],
    })
    out = normalize_bank_csv(df, "generic")
    assert len(out) == 1


def test_normalize_generic_day_first_dates():
    """Regression: '05/02/2025' was silently read as May 2 (month-first);
    ambiguous dates must follow the PDF parser's day-first heuristic."""
    df = pd.DataFrame({
        "Date": ["05/02/2025", "13/02/2025"],
        "Description": ["a", "b"],
        "Amount": ["-5", "-6"],
    })
    out = normalize_bank_csv(df, "generic")
    assert str(out.iloc[0]["date"])[:10] == "2025-02-05"
    assert str(out.iloc[1]["date"])[:10] == "2025-02-13"


def test_normalize_wise_dash_dates_day_first():
    """Regression: Wise's DD-MM-YYYY dates were parsed month-first."""
    df = pd.DataFrame({
        "Date": ["05-02-2025"],
        "Description": ["LIDL"],
        "Source amount (after fees)": ["-5.00"],
        "Source currency": ["EUR"],
    })
    out = normalize_bank_csv(df, "wise")
    assert str(out.iloc[0]["date"])[:10] == "2025-02-05"


def test_normalize_generic_serbian_dot_thousands():
    """Regression: '1.234' was read as 1.234; pure 3-digit dot groups are
    thousands separators (Serbian) and must parse as 1234."""
    df = pd.DataFrame({
        "Date": ["2025-01-15"], "Description": ["a"],
        "Amount": ["1.234"], "Currency": ["RSD"],
    })
    out = normalize_bank_csv(df, "generic")
    assert out.iloc[0]["amount"] == 1234.0


# ── Categorisation ────────────────────────────────────────────────────────────

def test_categorize_known_keyword():
    assert categorize_expense("LIDL 1234 BERLIN") == ("Groceries", "Groceries")
    assert categorize_expense("Netflix.com") == ("Entertainment", "Streaming Services")
    assert categorize_expense("SHELL station") == ("Transport", "Fuel")
    assert categorize_expense("mcdonald's") == ("Dining Out", "Restaurants & Takeaway")
    assert categorize_expense("Adobe subscription") == ("Subscriptions & Software", "Subscriptions & Software")
    assert categorize_expense("tax payment") == ("Fees & Taxes", "Taxes & Fees")
    assert categorize_expense("zara") == ("Shopping", "Clothing & Accessories")
    assert categorize_expense("rent") == ("Housing & Utilities", "Rent / Mortgage")


@pytest.mark.parametrize("description", [
    "TAXI BEOGRAD", "CURRENT ACCOUNT FEE", "DIGITAL OCEAN", "LAS VEGAS HOTEL",
    "WATERSTONES BOOKS", "STEAMBOAT TOUR", "GAŠA PEKARA", "GAS\u030cA PEKARA",
])
def test_categorize_ignores_a_keyword_inside_a_longer_word(description):
    assert categorize_expense(description) == ("Other", "Miscellaneous")


@pytest.mark.parametrize("description, subcategory", [
    ("NIS PETROL 123", "Fuel"), ("NETFLIX.COM", "Streaming Services"),
    ("LIDL0183", "Groceries"), ("H&M 0123", "Clothing & Accessories"),
    ("credit card payment", "Credit Card"), ("BP#123", "Fuel"),
    ("DIGITAL OCEAN DIGI MOBIL", "Internet & Phone"),  # the second place counts
    ("MCDONALDS 45", "Restaurants & Takeaway"), ("Otplata kredita", "Loan Repayment"),
])
def test_categorize_matches_whole_words_next_to_digits_and_symbols(description, subcategory):
    assert categorize_expense(description)[1] == subcategory


def test_categorize_finds_every_keyword_of_the_map():
    for keyword, result in KEYWORD_MAP.items():
        assert categorize_expense(f"POS {keyword.upper()} 12") == result, keyword


def test_categorize_unknown_falls_back_to_other():
    assert categorize_expense("XYZ unknown merchant") == ("Other", "Miscellaneous")


# ── Currency handling ─────────────────────────────────────────────────────────

def test_revolut_empty_currency_column_yields_blank():
    df = pd.DataFrame({
        "Started Date": ["2025-01-15"],
        "Description": ["Lidl shop"],
        "Amount": ["-23.50"],
        "Currency": [None],
    })
    out = normalize_bank_csv(df, "revolut")
    assert list(out.columns) == ["date", "description", "amount", "currency"]
    assert out.iloc[0]["currency"] == ""
    assert not out["currency"].isna().any()


def test_wise_empty_source_currency_column_yields_blank():
    df = pd.DataFrame({
        "Date": ["2025-01-15"],
        "Description": ["Transfer"],
        "Source amount (after fees)": ["-100.00"],
        "Source currency": [None],
    })
    out = normalize_bank_csv(df, "wise")
    assert out.iloc[0]["currency"] == ""


def test_missing_currency_column_yields_blank():
    """A statement with no currency column at all must leave the currency
    blank so the bulk Statement-currency selector decides it."""
    df = pd.DataFrame({
        "Date": ["2025-01-15"],
        "Description": ["Transfer"],
        "Amount": ["-100.00"],
    })
    out = normalize_bank_csv(df, "generic")
    assert out.iloc[0]["currency"] == ""


def test_revolut_currency_values_uppercased_and_preserved():
    df = pd.DataFrame({
        "Started Date": ["2025-01-15", "2025-01-16"],
        "Description": ["Lidl", "Shell"],
        "Amount": ["-23.50", "-50"],
        "Currency": ["eur", "USD"],
    })
    out = normalize_bank_csv(df, "revolut")
    assert list(out["currency"]) == ["EUR", "USD"]


def test_clean_currency_never_produces_nan():
    assert list(_clean_currency(pd.Series([None, "", " rSd "])) ) == ["", "", "RSD"]


# ── Save path (apply_bank_import) ──────────────────────────────────────────────

TEST_USERNAME = "bankimport_test_user"
TEST_EMAIL    = "bankimport_test@example.com"

RATES = {"EUR": 1.0, "RSD": 117.0}  # the default rates


def _suggest(monkeypatch, category, source, confidence=None, version=None):
    monkeypatch.setattr(
        bank_import_commands, "_suggest_rows",
        lambda descriptions, *_: [{
            "category": category, "subcategory": None, "source": source,
            "confidence": confidence, "model_version": version,
            "subcategory_source": None, "subcategory_confidence": None,
        } for _description in descriptions])


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"),
                      "Bank Import Tester")
    yield uid
    delete_user_account(uid)


def _row(**overrides):
    base = {
        "date": date(2025, 6, 3),
        "description": "Lidl",
        "amount": 1000.0,
        "currency": "RSD",
        "amount_eur": 999.0,  # stale pre-editor value on purpose
        "category": "Food & Dining",
        "subcategory": "Groceries",
    }
    base.update(overrides)
    return base


def _save(user_id, *rows):
    return apply_bank_import(user_id, list(rows))["summary"]


def test_edited_amount_and_currency_drive_eur(test_user):
    """The saved EUR must come from the edited amount/currency — the
    pre-editor amount_eur (999.0) must be ignored."""
    assert _save(test_user, _row())["imported"] == 1
    df = get_expenses(test_user)
    assert len(df) == 1
    assert df.iloc[0]["amount_eur"] == pytest.approx(1000 / 117, abs=1e-4)
    assert df.iloc[0]["amount"] == 1000.0
    assert df.iloc[0]["currency"] == "RSD"


TICKETS = ("Date,Description,Amount,Currency\n"
           "2026-12-01,Bus ticket,-1.00,EUR\n"
           "2026-12-01,Coffee,-2.50,EUR\n"
           "2026-12-01,Bus ticket,-1.00,EUR\n")


def _import_file(user_id, text, currency=None, tick=(), untick=()):
    """Preview a file and import it as the Import page does. ``tick`` and
    ``untick`` are the row numbers that the user changes in the review."""
    preview = bank_import_commands.preview_bank_import(
        user_id, "statement.csv", text.encode(), statement_currency=currency)
    fields = ("date", "description", "amount", "currency")
    rows, left_out = [], []
    for i, row in enumerate(preview["rows"]):
        if i in tick or (not row["duplicate"] and i not in untick):
            rows.append({k: row[k] for k in (*fields, "category", "subcategory")})
        elif row["duplicate"]:
            left_out.append({k: row[k] for k in fields})
    summary = apply_bank_import(
        user_id, rows, statement_currency=preview["statement_currency"],
        skipped_duplicates=left_out)["summary"]
    return preview["counts"], summary


@pytest.mark.parametrize("tracked, imported", [(0, 2), (1, 1), (2, 0), (3, 0)])
def test_equal_rows_are_counted(test_user, tracked, imported):
    ticket = _row(date=date(2026, 12, 1), description="bus  TICKET", amount=1, currency="EUR")
    assert _save(test_user, *[ticket] * tracked)["imported"] == tracked
    counts, summary = _import_file(test_user, TICKETS)
    assert counts["importable"] == summary["imported"] == imported + 1  # + the coffee
    assert counts["duplicate"] == 2 - imported
    assert len(get_expenses(test_user)) == tracked + imported + 1
    counts, summary = _import_file(test_user, TICKETS)
    assert counts["importable"] == summary["imported"] == 0


def test_removed_and_added_rows_keep_the_count(test_user):
    assert _import_file(test_user, TICKETS, untick=(0,))[1]["imported"] == 2
    # One ticket is tracked now, so the file offers only the other one.
    counts, _ = _import_file(test_user, TICKETS, untick=(2,))
    assert counts["duplicate"] == 2 and counts["importable"] == 1
    # A duplicate that the user ticks is skipped, the other ticket is imported.
    _, summary = _import_file(test_user, TICKETS, tick=(0,))
    assert (summary["imported"], summary["skipped_duplicate"]) == (1, 1)
    assert len(get_expenses(test_user)) == 3


@pytest.mark.parametrize("currency_column", [True, False])
def test_new_rate_adds_no_rows(test_user, currency_column):
    lines = [f"2026-12-{i:02d},Shop {i},-{i}.37" for i in range(1, 21)]
    text = ("Date,Description,Amount,Currency\n" + "".join(f"{x},USD\n" for x in lines)
            if currency_column else
            "Date,Description,Amount\n" + "".join(f"{x}\n" for x in lines))
    currency = None if currency_column else "USD"
    for rate, new in ((1.10, 20), (1.10, 0), (1.105, 0), (1.18, 0)):
        save_settings(test_user, {"currency_rates": {"USD": rate}})
        counts, summary = _import_file(test_user, text, currency)
        assert counts["importable"] == summary["imported"] == new
    assert len(get_expenses(test_user)) == 20


def test_same_number_in_another_currency_is_no_duplicate(test_user):
    assert _save(test_user, _row(currency="USD"), _row(currency="EUR"))["imported"] == 2
    assert _save(test_user, _row(currency="usd"), _row(currency=""))["skipped_duplicate"] == 2


def test_nan_amount_skipped(test_user):
    row = _row(amount=float("nan"))
    assert _save(test_user, row)["skipped_invalid"] == 1
    assert get_expenses(test_user).empty


def test_empty_currency_treated_as_eur(test_user):
    rows = [_row(currency=cur, amount=12.5, description=f"Lidl {i}")
            for i, cur in enumerate((None, float("nan"), ""))]
    assert _save(test_user, *rows)["imported"] == 3
    df = get_expenses(test_user)
    assert len(df) == 3
    assert set(df["currency"]) == {"EUR"}
    assert set(df["amount_eur"]) == {12.5}


def test_unknown_currency_returns_nan_and_is_skipped(test_user):
    """An unknown non-empty currency must not convert 1:1 — it yields NaN so
    the save path rejects the row."""
    assert math.isnan(_to_eur_amount(50.0, "XYZ", RATES))
    assert _save(test_user, _row(currency="XYZ", amount=50.0))["skipped_invalid"] == 1
    assert get_expenses(test_user).empty


def test_to_eur_amount_nan_currency_treated_as_eur():
    """NaN/blank currency is treated as EUR, never stringified to 'NAN'."""
    for cur in (None, float("nan"), "", " ", "EUR", "eur"):
        assert _to_eur_amount(12.5, cur, RATES) == pytest.approx(12.5)


def test_to_eur_amount_converts_known_currency():
    assert _to_eur_amount(1170.0, "RSD", RATES) == pytest.approx(10.0)
    assert _to_eur_amount(50.0, "EUR", RATES) == pytest.approx(50.0)


def test_suggestion_telemetry_recorded(test_user, monkeypatch):
    """Measurement-first ML: the import must record the suggestion source,
    confidence, model version, normalized merchant, and acceptance."""
    _suggest(monkeypatch, "Food & Dining", "classifier", 0.87, 4)  # the final category
    assert _save(test_user, _row())["imported"] == 1
    saved = get_expenses(test_user).iloc[0]
    assert saved["suggest_source"] == "classifier"
    assert saved["suggest_confidence"] == pytest.approx(0.87)
    assert saved["suggest_model_version"] is not None
    assert saved["suggest_merchant"] == "lidl"
    assert saved["suggest_accepted"] == True  # noqa: E712 (numpy bool)


def test_corrected_suggestion_recorded_as_not_accepted(test_user, monkeypatch):
    _suggest(monkeypatch, "Transport", "keywords")  # user corrected it to Food & Dining
    assert _save(test_user, _row())["imported"] == 1
    saved = get_expenses(test_user).iloc[0]
    assert saved["suggest_source"] == "keywords"
    assert saved["suggest_accepted"] == False  # noqa: E712 (numpy bool)
    assert saved["suggest_model_version"] is None


def test_the_import_uses_the_stored_rate_after_an_invalid_row(test_user):
    save_settings(test_user, {"currency_rates": {"RSD": 125.0}})
    assert _save(test_user, _row(currency="XYZ"), _row()) == {
        "imported": 1, "skipped_duplicate": 0, "skipped_invalid": 1, "failed": 0,
    }
    saved = get_expenses(test_user).iloc[0]
    assert saved["amount_eur"] == 8.0
    assert saved["suggest_category"] == "Groceries"


def test_review_rolls_back_expenses_and_audit_if_revision_fails(test_user, monkeypatch):
    import db

    revision = db.get_data_revision(test_user)
    audit_ids = list(db.get_audit_log(test_user)["id"])

    def fail_revision(*args, **kwargs):
        raise RuntimeError("revision unavailable")

    monkeypatch.setattr(db, "bump_data_revision", fail_revision)
    with pytest.raises(RuntimeError, match="revision unavailable"):
        _save(test_user, _row(), _row(description="Aldi"))
    assert get_expenses(test_user).empty
    assert list(db.get_audit_log(test_user)["id"]) == audit_ids
    assert db.get_data_revision(test_user) == revision


# ── FIX 1: NaN description cleared in the editor must not persist as 'nan' ───────

def test_cleared_description_cell_skipped(test_user):
    """A cleared description can arrive as float NaN; that must
    be coerced to empty and the row skipped (not stored as literal 'nan')."""
    row = _row(description=float("nan"))
    assert _save(test_user, row)["skipped_invalid"] == 1
    assert get_expenses(test_user).empty


def test_literal_nan_description_skipped(test_user):
    """The string 'nan'/'NaN' (case-insensitive) must also be treated as empty."""
    row = _row(description="NaN")
    assert _save(test_user, row)["skipped_invalid"] == 1
    assert get_expenses(test_user).empty


# ── FIX 2: signed thousands separators must match pdf_import parity ─────────────

_PARITY_TOKENS = ["1.234", "-1.234", "1,234", "-1,234", "+1,234", "12.345.678"]


@pytest.mark.parametrize("tok", _PARITY_TOKENS)
def test_signed_thousands_parity_with_pdf_import(tok):
    """Every locale-aware amount token must parse identically through
    _to_numeric_locale and pdf_import._parse_amount_token."""
    series = pd.Series([tok])
    bank_val = float(_to_numeric_locale(series).iloc[0])
    pdf_val = _parse_amount_token(tok)
    assert pdf_val is not None
    assert bank_val == pytest.approx(pdf_val)


def test_signed_dot_thousands_pure_value():
    assert float(_to_numeric_locale(pd.Series(["-1.234"])).iloc[0]) == -1234.0
    assert float(_to_numeric_locale(pd.Series(["+1.234"])).iloc[0]) == 1234.0


def test_signed_comma_thousands_pure_value():
    assert float(_to_numeric_locale(pd.Series(["-1,234"])).iloc[0]) == -1234.0
    assert float(_to_numeric_locale(pd.Series(["1,234"])).iloc[0]) == 1234.0


def test_comma_decimal_unaffected_by_sign_fix():
    """'1,5' is a decimal (not thousands) and must stay 1.5; sign preserved."""
    assert float(_to_numeric_locale(pd.Series(["1,5"])).iloc[0]) == 1.5
    assert float(_to_numeric_locale(pd.Series(["-1,5"])).iloc[0]) == -1.5


# ── FIX 3: generic CSV picks the right amount column ─────────────────────────────

def test_generic_csv_finds_amount_by_alias():
    """A generic CSV with {Date, Payee, Value, Currency} must use the 'Value'
    column (not 'Currency') so amounts are parsed and rows are retained."""
    df = pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02"],
        "Payee": ["Lidl", "Shell"],
        "Value": ["-10.00", "-20.00"],
        "Currency": ["USD", "USD"],
    })
    out = normalize_bank_csv(df, "generic")
    assert list(out.columns) == ["date", "description", "amount", "currency"]
    assert len(out) == 2
    assert out.iloc[0]["amount"] == -10.00
    assert out.iloc[1]["amount"] == -20.00


def test_generic_csv_currency_not_selected_as_amount():
    """Regression guard: 'Currency' must never be mistaken for the amount
    column (which previously dropped every row via dropna on NaN amounts)."""
    df = pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02"],
        "Payee": ["Lidl", "Shell"],
        "Value": ["10.00", "20.00"],
        "Currency": ["EUR", "EUR"],
    })
    out = normalize_bank_csv(df, "generic")
    assert len(out) == 2
    assert out.iloc[0]["amount"] == 10.00


def test_generic_csv_without_amount_column_is_rejected():
    """The last column is never guessed as the amount."""
    df = pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02"],
        "Payee": ["Lidl", "Shell"],
        "Stuff": ["10.00", "20.00"],
    })
    with pytest.raises(ImportFileInvalid, match="amount column"):
        normalize_bank_csv(df, "generic")


# ── NJO-133: balance column, separate debit and credit columns ────────────────

def _read(text):
    df = bank_import_commands._read_csv_dataframe(text.encode("utf-8"))
    return normalize_bank_csv(df, detect_bank_format(df))


def test_balance_is_not_the_amount():
    out = _read("Datum;Opis;Isplata;Uplata;Stanje\n"
                "01.12.2026;LIDL SRBIJA;2.350,40;;97.649,60\n"
                "02.12.2026;PLATA;;90.000,00;187.649,60\n")
    assert out["amount"].tolist() == [-2350.40, 90000.0]
    assert out["description"].tolist() == ["LIDL SRBIJA", "PLATA"]


@pytest.mark.parametrize("header", [
    "Datum;Opis;Isplata;Uplata;Stanje",
    "Datum;Opis;Duguje;Potražuje;Saldo",
    "Datum;Opis;Zaduženje;Odobrenje;Stanje",
    "Датум;Опис;Исплата;Уплата;Стање",
    "Date;Description;Debit;Credit;Balance",
    "Date;Description;Debit Amount;Credit Amount;Running balance",
    "Date;Description;Paid out;Paid in;Balance",
    "date;description;money_out;money_in;running_balance",
    "Date;Description;Withdrawals;Deposits;Balance",
    "Buchungstag;Verwendungszweck;Soll;Haben;Saldo",
    "Buchungstag;Verwendungszweck;Belastung;Gutschrift;Kontostand",
    "Datum;Text;Ausgang;Eingang;Saldo",
    "Datum;Opis;Isplata sa računa;Uplata na račun;Stanje",
])
@pytest.mark.parametrize("empty", ["", "0,00"])
@pytest.mark.parametrize("order", [(0, 1, 2, 3, 4), (0, 1, 3, 2, 4),
                                   (4, 0, 1, 2, 3), (0, 4, 1, 2, 3)])
def test_debit_and_credit_columns(header, empty, order):
    lines = [header.split(";"),
             ["01.12.2026", "Shop", "2.350,40", empty, "97.649,60"],
             ["02.12.2026", "Salary", empty, "90.000,00", "187.649,60"]]
    out = _read("\n".join(";".join(line[i] for i in order) for line in lines))
    assert out["amount"].tolist() == [-2350.40, 90000.0]
    assert out["description"].tolist() == ["Shop", "Salary"]
    assert out["date"].tolist() == [date(2026, 12, 1), date(2026, 12, 2)]


def test_debits_that_already_have_a_minus_stay_negative():
    out = _read("Date;Description;Debit;Credit\n"
                "2026-12-01;Shop;-12,50;\n2026-12-02;Salary;;900,00\n")
    assert out["amount"].tolist() == [-12.5, 900.0]


@pytest.mark.parametrize("sign", [1, -1])
def test_reversed_debit_has_the_other_sign(sign):
    out = _read("Date;Description;Debit;Credit\n"
                f"2026-12-01;Shop;{sign * 10};\n2026-12-02;Cafe;{sign * 20};\n"
                f"2026-12-03;Refund;{sign * -5};\n")
    assert out["amount"].tolist() == [-10.0, -20.0, 5.0]


def test_row_without_debit_and_credit_is_dropped():
    out = _read("Date;Description;Debit;Credit;Balance\n"
                "2026-12-01;Opening balance;;;500,00\n"
                "2026-12-02;Shop;12,50;;487,50\n")
    assert out["amount"].tolist() == [-12.5]


@pytest.mark.parametrize("header", [
    "Stanje;Datum;Opis;Iznos", "Datum;Saldo;Opis;Betrag",
    "Date;Total balance;Description;Amount",
    "Date;Value date;Description;Amount",
    "Datum;Svrha uplate;Račun zaduženja;Iznos",
    "Date;Debit account;Credit account;Amount",
    "Date;Description;Debit/Credit;Amount",
])
def test_other_columns_are_not_the_amount(header):
    names = header.split(";")
    row = ["01.12.2026" if n in ("Datum", "Date", "Value date")
           else "-12,50" if n in ("Iznos", "Betrag", "Amount")
           else "777,00" for n in names]
    out = _read(header + "\n" + ";".join(row) + "\n")
    assert out["amount"].tolist() == [-12.5]


@pytest.mark.parametrize("text, amounts", [
    # The layout of a DKB export: "Umsatztyp" holds text, not an amount.
    ("Buchungsdatum;Wertstellung;Status;Zahlungspflichtige*r;Zahlungsempfänger*in;"
     "Verwendungszweck;Umsatztyp;Betrag (€);Kundenreferenz\n"
     "01.12.26;01.12.26;Gebucht;A;Shop;Einkauf;Ausgang;-12,50;\n", [-12.5]),
    ("Date;Description;Amount;Debit;Credit\n"
     "2026-12-01;Shop;-12,50;D;\n2026-12-02;Refund;50,00;;C\n", [-12.5, 50.0]),
    ("Date;Description;Amount;Debit;Credit\n2026-12-01;Shop;-12,50;;\n", [-12.5]),
    ("Date;Description;Debit currency;Credit currency;Amount\n"
     "2026-12-01;Shop;EUR;EUR;-12,50\n", [-12.5]),
    ("Datum;Name;Lastschrifttyp;Gutschriftsart;Betrag\n"
     "01.12.2026;Shop;Basis;Keine;-12,50\n", [-12.5]),
    ("Datum;Name;Umsatz;Betrag\n01.12.2026;Shop;;-12,50\n", [-12.5]),
    ("Date;Description;Debit;Credit limit\n2026-12-01;Shop;12,50;1000\n", [12.5]),
    ("Datum;Opis;Isplata;Uplata;Stanje\n01.12.2026;Shop;12,50;;500,00\n", [-12.5]),
])
def test_amount_columns_must_hold_numbers(text, amounts):
    assert _read(text)["amount"].tolist() == amounts


def test_file_with_only_a_header_has_no_rows():
    assert _read("Date;Description;Amount\n").empty


@pytest.mark.parametrize("balance", ["Stanje", "Saldo", "Balance", "Running balance"])
def test_file_with_only_a_balance_is_rejected(balance):
    with pytest.raises(ImportFileInvalid, match="amount column"):
        _read(f"Date;Description;{balance}\n2026-12-01;Shop;500,00\n")


def test_single_debit_column_keeps_its_values():
    out = _read("Datum;Opis;Isplata;Stanje\n01.12.2026;Shop;12,50;500,00\n")
    assert out["amount"].tolist() == [12.5]


# ── NJO-145: a dot for thousands when no amount has decimals ──────────────────

@pytest.mark.parametrize("text, amounts", [
    ("Datum;Opis;Iznos\n01.12.2026;A;-2.350\n", [-2350.0]),
    ("Datum;Opis;Isplata;Uplata\n01.12.2026;A;2.350;\n02.12.2026;B;;90.000\n",
     [-2350.0, 90000.0]),
    ("Datum;Opis;Iznos;Stanje\n01.12.2026;A;-2.350;97.649,60\n", [-2350.0]),
    ("Datum,Opis,Iznos\n01.12.2026,A,-2.350\n", [-2350.0]),
    ("Datum\tOpis\tIznos\n01.12.2026\tA\t-2.350\n", [-2350.0]),
])
def test_dot_thousands_without_decimals(text, amounts):
    assert _read(text)["amount"].tolist() == amounts


@pytest.mark.parametrize("amount, value", [
    ("12.50", 12.5), ("-10", -10.0), ("1,234.56", 1234.56), ("1.234,56", 1234.56),
    ("12.5", 12.5), ("0.125", 0.125), ("1234.567", 1234.567), ("1.234.567", 1234567.0),
])
def test_clear_amounts_are_read_as_written(amount, value):
    out = _read(f"Date;Description;Amount\n2026-12-01;A;{amount}\n")
    assert out["amount"].tolist() == [value]


@pytest.mark.parametrize("other, value", [
    ("-12.50", -12.345), ("-1,234.56", -12.345), ("-1234.500", -12.345),
    ("-12,50", -12345.0), ("-1.234,56", -12345.0), ("-1.234.567", -12345.0),
    ("-10", -12345.0),
])
def test_other_amounts_decide_what_three_digits_after_a_dot_mean(other, value):
    out = _read(f"Date;Description;Amount\n2026-12-01;A;-12.345\n2026-12-02;B;{other}\n")
    assert out["amount"].iloc[0] == value


@pytest.mark.parametrize("text", [
    "Date;Description;Amount\n2026-12-01;A;-12.345\n2026-12-02;B;-12.50\n2026-12-03;C;-12,50\n",
    "Date;Description;Amount;Balance\n2026-12-01;A;-12.345;500.00\n",
    "Date;Description;Amount;Balance\n2026-12-01;A;-12.345;500,00\n2026-12-02;B;-12.50;487,50\n",
])
def test_unclear_thousands_are_rejected(text):
    with pytest.raises(ImportFileInvalid, match="-12.345 is not clear"):
        _read(text)


@pytest.mark.parametrize("header, row", [
    ("Started Date,Description,Amount,Currency", "2026-12-01,A,{},EUR"),
    ("Date,Payee,Amount (EUR)", "2026-12-01,A,{}"),
    ("Date,Description,Source amount (after fees),Source currency", "2026-12-01,A,{},EUR"),
])
def test_known_banks_use_a_dot_for_decimals(header, row):
    for amount, value in (("-12.50", -12.5), ("-10", -10.0), ("-12.345", -12.345)):
        assert _read(f"{header}\n{row.format(amount)}\n")["amount"].tolist() == [value]


def test_empty_cells_stay_empty_and_numbers_in_text_stay_as_written():
    out = _read("Date;Description;Amount;Currency\n2026-12-01;;-1.50;\n"
                ";No date;-2.50;EUR\n2026-12-03;No amount;;EUR\n2026-12-04;0042;-3.50;usd\n")
    assert out["description"].tolist() == ["", "0042"]
    assert out["currency"].tolist() == ["", "USD"]
    assert out["amount"].tolist() == [-1.5, -3.5]


# ── NJO-146: other ways to write an amount, and rows that cannot be read ──────

@pytest.mark.parametrize("amount, value", [
    ("1 234,56", 1234.56), ("1 234.56", 1234.56), ("-1 234 567,5", -1234567.5),
    ("1\u00a0234,56", 1234.56), ("1\u202f234", 1234.0),
    ("\u221212,50", -12.5), ("\u2013 1 234,56", -1234.56),
    ("(12.50)", -12.5), ("(1 234,56)", -1234.56), ("12,50-", -12.5),
    ("1.234,56 \u2212", -1234.56),
])
def test_spaces_long_minus_brackets_and_minus_at_the_end(amount, value):
    out = _read(f"Date;Description;Amount\n2026-12-01;A;{amount}\n2026-12-02;B;2\n")
    assert out["amount"].tolist() == [value, 2.0]
    assert out.attrs["unreadable"] == 0


@pytest.mark.parametrize("amount", [
    "€12.50", "12.50 EUR", "$12.50", "12 34,56", "1 234,567", "(-12.50)", "12,-", "abc", "inf",
])
def test_other_amounts_are_counted_and_not_guessed(amount):
    out = _read(f"Date;Description;Amount\n2026-12-01;A;{amount}\n2026-12-02;B;2,00\n")
    assert out["amount"].tolist() == [2.0]
    assert out.attrs["unreadable"] == 1


@pytest.mark.parametrize("header, row", [
    ("Started Date,Description,Amount,Currency", "{},A,{},EUR"),
    ("Date,Payee,Amount (EUR)", "{},A,{}"),
    ("Date,Description,Source amount (after fees),Source currency", "{},A,{},EUR"),
    ("Date,Description,Amount", "{},A,{}"),
])
def test_unreadable_dates_and_amounts_are_counted_and_empty_amounts_are_not(header, row):
    cells = [("2026-12-01", "-2.00"), ("soon", "-3.00"), ("", "-4.00"), ("2026-12-02", "x"),
             ("soon", "x"), ("2026-12-03", ""), ("soon", ""), ("2026-12-04", "-")]
    out = _read("\n".join([header, *(row.format(*cell) for cell in cells)]))
    assert out["amount"].tolist() == [-2.0]
    assert out.attrs["unreadable"] == 4


def test_unreadable_debit_or_credit_is_counted_once():
    out = _read("Date;Description;Debit;Credit\n2026-12-01;Shop;12,50;0,00\n"
                "2026-12-02;Sign;€5,00;0,00\n2026-12-03;Both;€5,00;x\n"
                "2026-12-04;Empty;;\n2026-12-05;Dash;-;900,00\n2026-12-06;Zero;0,00;0,00\n")
    assert out["amount"].tolist() == [-12.5, 900.0, 0.0]
    assert out.attrs["unreadable"] == 2


def test_an_amount_with_spaces_shows_what_a_dot_means():
    out = _read("Date;Description;Amount\n2026-12-01;A;-12.345\n2026-12-02;B;-1 234.56\n")
    assert out["amount"].tolist() == [-12.345, -1234.56]


# ── NJO-139: incoming payments are counted and never shown as expenses ────────

SIGNED = "Date;Description;Amount;Currency\n"
COLUMNS = "Datum;Opis;Isplata;Uplata\n"


@pytest.mark.parametrize("text, invert, shown, incoming", [
    (SIGNED + "2026-12-01;Shop;-5,00;EUR\n2026-12-02;Salary;90.000,00;RSD\n"
     "2026-12-03;Refund;1,25;EUR\n2026-12-04;Refund;1,25;\n", False,
     [5.0], {"EUR": 2.5, "RSD": 90000.0}),
    (SIGNED + "2026-12-01;Shop;5,00;EUR\n2026-12-02;Salary;-90,00;EUR\n", True,
     [5.0], {"EUR": 90.0}),
    # Only one sign and no known direction: a list of expenses.
    (SIGNED + "2026-12-01;Shop;5,00;EUR\n", False, [5.0], {}),
    (SIGNED + "2026-12-01;Shop;-5,00;EUR\n", False, [5.0], {}),
    # "Invert amounts" says that a minus is an incoming payment.
    (SIGNED + "2026-12-01;Shop;5,00;EUR\n", True, [5.0], {}),
    (SIGNED + "2026-12-01;Salary;-5,00;RSD\n", True, [], {"RSD": 5.0}),
    # The columns or the bank format tell the direction.
    (COLUMNS + "01.12.2026;Plata;;90.000,00\n", False, [], {"EUR": 90000.0}),
    (COLUMNS + "01.12.2026;Plata;-;90.000,00\n", False, [], {"EUR": 90000.0}),
    (COLUMNS + "01.12.2026;Plata;;90.000,00\n", True, [90000.0], {}),
    (COLUMNS + "01.12.2026;Shop;5,00;\n", False, [5.0], {}),
    ("Datum;Opis;Uplata\n01.12.2026;Plata;90.000,00\n", False, [], {"EUR": 90000.0}),
    ("Started Date,Description,Amount,Currency\n2026-12-01,Top-up,50.00,EUR\n",
     False, [], {"EUR": 50.0}),
])
def test_incoming_payments_are_counted(test_user, text, invert, shown, incoming):
    preview = bank_import_commands.preview_bank_import(
        test_user, "statement.csv", text.encode(), invert_sign=invert)
    assert [row["amount"] for row in preview["rows"]] == shown
    assert {t["currency"]: t["amount"] for t in preview["incoming_totals"]} == incoming
    counts = preview["counts"]
    assert counts["total"] + counts["incoming"] == len(text.splitlines()) - 1


def test_file_with_only_zero_amounts_is_rejected(test_user):
    with pytest.raises(ImportFileInvalid, match="No importable rows"):
        bank_import_commands.preview_bank_import(
            test_user, "statement.csv", (COLUMNS + "01.12.2026;Plata;0,00;0,00\n").encode())
