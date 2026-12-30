"""
Tests for PDF bank statement parsing, including generated borderless PDFs.
"""

from datetime import date

import pandas as pd
import pymupdf
import pytest

import pdf_import
from pdf_import import (
    _classify_columns,
    _parse_amount_token,
    _parse_date_token,
    extract_transactions_from_pdf,
    parse_table_rows,
    parse_text_lines,
)


# --- Existing tests (kept passing) -------------------------------------------

def test_parse_text_lines_eu_dates_and_amounts():
    text = ("01.02.2025 MAXI SUPERMARKET BEOGRAD -1.234,56\n"
            "15/02/2025 KAFETERIJA -3,50\n"
            "2025-02-20 NETFLIX.COM -12.99\n"
            "Random line without amounts\n")
    rows = parse_text_lines(text)
    assert len(rows) == 3
    assert rows[0]["date"] == date(2025, 2, 1)
    assert rows[0]["amount"] == pytest.approx(-1234.56)
    assert rows[1]["date"] == date(2025, 2, 15)
    assert rows[2]["date"] == date(2025, 2, 20)
    assert rows[2]["amount"] == pytest.approx(-12.99)


def test_parse_text_lines_comma_decimal_without_thousands():
    """Regression: '1234,56' must parse as 1234.56, not 234.56."""
    rows = parse_text_lines("05.04.2025 SOMETHING -1234,56")
    assert rows[0]["amount"] == pytest.approx(-1234.56)


def test_parse_text_lines_skips_lines_without_date_or_amount():
    rows = parse_text_lines("hello world\n02.03.2025 no amount here\n")
    assert rows == []


def test_parse_table_rows():
    # Header uses a generic "Amount" column: a *Debit* column now correctly
    # negates its values, so sign-preserving extraction is covered here with a
    # generic amount column (see the debit/credit regression tests below).
    rows = [
        ["Date", "Description", "Amount"],
        ["01.03.2025", "ELECTRICITY BILL", "-45.00"],
        ["02.03.2025", "SALARY", "1200.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 2
    assert out[0]["description"] == "ELECTRICITY BILL"
    assert out[0]["amount"] == pytest.approx(-45.0)
    assert out[1]["amount"] == pytest.approx(1200.0)


def test_extract_transactions_from_pdf_tables_path(monkeypatch):
    class FakePage:
        def extract_tables(self):
            return [[["01.04.2025", "LIDL", "-20.00"]]]

        def extract_text(self):
            return ""

    class FakePdf:
        pages = [FakePage()]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdf_import.pdfplumber, "open", lambda _: FakePdf())
    df = extract_transactions_from_pdf(b"fake-pdf-bytes")
    assert list(df.columns) == ["date", "description", "amount", "currency"]
    assert len(df) == 1
    assert df.iloc[0]["description"] == "LIDL"
    assert df.iloc[0]["amount"] == pytest.approx(-20.0)


def test_extract_transactions_from_pdf_text_fallback(monkeypatch):
    class FakePage:
        def extract_tables(self):
            return []

        def extract_text(self):
            return "05.04.2025 GYM MEMBERSHIP -25.00"

    class FakePdf:
        pages = [FakePage()]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdf_import.pdfplumber, "open", lambda _: FakePdf())
    df = extract_transactions_from_pdf(b"fake")
    assert len(df) == 1
    assert df.iloc[0]["description"] == "GYM MEMBERSHIP"


# --- Amount token parsing ----------------------------------------------------

def test_parse_amount_token_serbian_thousands():
    assert _parse_amount_token("1.200") == pytest.approx(1200.0)


def test_parse_amount_token_integer():
    assert _parse_amount_token("1200") == pytest.approx(1200.0)


def test_parse_amount_token_parenthesised_negative():
    assert _parse_amount_token("(45.00)") == pytest.approx(-45.0)


def test_parse_amount_token_trailing_minus():
    assert _parse_amount_token("45.00-") == pytest.approx(-45.0)


def test_parse_amount_token_both_separators():
    assert _parse_amount_token("1.234,56") == pytest.approx(1234.56)
    assert _parse_amount_token("1,234.56") == pytest.approx(1234.56)


def test_parse_amount_token_currency_symbols():
    assert _parse_amount_token("€1.200") == pytest.approx(1200.0)
    assert _parse_amount_token("1.200,00 €") == pytest.approx(1200.0)


def test_parse_amount_token_date_is_not_amount():
    assert _parse_amount_token("2025.01.02") is None
    assert _parse_amount_token("05.04.2025") is None


# --- Date parsing ------------------------------------------------------------

def test_parse_date_token_iso_dot_and_slash():
    assert _parse_date_token("2025.01.02") == date(2025, 1, 2)
    assert _parse_date_token("2025/01/02") == date(2025, 1, 2)
    assert _parse_date_token("2025-02-20") == date(2025, 2, 20)


def test_parse_date_token_day_first_heuristic():
    # first token > 12 -> day-first
    assert _parse_date_token("13.01.2025") == date(2025, 1, 13)
    # second token > 12 -> month-first
    assert _parse_date_token("01.13.2025") == date(2025, 1, 13)
    # default remains day-first
    assert _parse_date_token("01.02.2025") == date(2025, 2, 1)


# --- Column classification ---------------------------------------------------

def test_classify_columns_serbian_headers():
    rows = [["Datum", "Opis", "Duguje", "Potražuje", "Saldo"]]
    roles = _classify_columns(rows)
    assert roles == {0: "date", 1: "description", 2: "debit", 3: "credit", 4: "balance"}


def test_parse_table_rows_balance_column_ignored():
    rows = [
        ["Date", "Description", "Amount", "Balance"],
        ["01.02.2025", "LIDL", "-20.00", "980.00"],
        ["02.02.2025", "PAY", "100.00", "1080.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 2
    assert out[0]["amount"] == pytest.approx(-20.0)
    assert out[1]["amount"] == pytest.approx(100.0)


def test_parse_table_rows_debit_negative_credit_positive():
    rows = [
        ["Datum", "Opis", "Duguje", "Potražuje", "Saldo"],
        ["01.02.2025", "LIDL", "45.00", "", "955.00"],
        ["02.02.2025", "SALARY", "", "1200.00", "2155.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 2
    assert out[0]["amount"] == pytest.approx(-45.0)
    assert out[1]["amount"] == pytest.approx(1200.0)
    assert out[1]["description"] == "SALARY"


def test_parse_table_rows_headerless_balance_heuristic():
    rows = [
        ["01.02.2025", "LIDL", "-20.00", "980.00"],
        ["02.02.2025", "ATM", "-50.00", "930.00"],
        ["03.02.2025", "SHOP", "-30.00", "900.00"],
        ["04.02.2025", "CAFE", "-10.00", "890.00"],
    ]
    out = parse_table_rows(rows)
    assert [r["amount"] for r in out] == pytest.approx([-20.0, -50.0, -30.0, -10.0])
    assert out[0]["description"] == "LIDL"


def test_parse_table_rows_filters_zero_and_keeps_large_amounts_for_validation():
    rows = [
        ["01.02.2025", "ZERO", "0.00"],
        ["02.02.2025", "HUGE", "2000000.00"],
        ["03.02.2025", "OK", "-50.00"],
    ]
    out = parse_table_rows(rows)
    assert [r["amount"] for r in out] == pytest.approx([2000000.0, -50.0])


# --- Text fallback -----------------------------------------------------------

@pytest.mark.parametrize("amount", ["-1.234.567,89", "-1234567,89", "-1 234 567,89"])
@pytest.mark.parametrize("separator", [" ", "\n"])
def test_parse_text_lines_keeps_large_amounts_for_validation(amount, separator):
    rows = parse_text_lines(f"01.12.2026 FLAT{separator}{amount}\n02.12.2026 SHOP -20,00")
    assert [r["amount"] for r in rows] == pytest.approx([-1234567.89, -20.0])
    assert [r["description"] for r in rows] == ["FLAT", "SHOP"]


def test_parse_text_lines_trailing_balance_uses_first_amount():
    rows = parse_text_lines("01.02.2025 LIDL -20.00 980.00")
    assert len(rows) == 1
    assert rows[0]["amount"] == pytest.approx(-20.0)
    assert rows[0]["description"] == "LIDL"


def test_parse_text_lines_wrapped_description_continuation():
    text = "01.02.2025 LIDL -20.00 980.00\nPURCHASE GROCERIES\n"
    rows = parse_text_lines(text)
    assert len(rows) == 1
    assert rows[0]["description"] == "LIDL PURCHASE GROCERIES"


def test_parse_text_lines_yyyy_mm_dd_date():
    rows = parse_text_lines("2025.01.02 TRANSFER 50.00")
    assert len(rows) == 1
    assert rows[0]["date"] == date(2025, 1, 2)


def test_parse_text_lines_skips_noise_lines():
    text = "01.02.2025 LIDL -20.00\nClosing balance\n"
    rows = parse_text_lines(text)
    assert len(rows) == 1
    assert rows[0]["description"] == "LIDL"


# --- Borderless table fallback -----------------------------------------------

def test_extract_transactions_from_pdf_borderless_table_fallback(monkeypatch):
    class FakePage:
        def __init__(self):
            self.calls = []

        def extract_tables(self, settings=None):
            self.calls.append(settings)
            if settings and settings.get("vertical_strategy") == "text":
                return [[["05.04.2025", "SHOP", "-30.00"]]]
            return []

        def extract_text(self):
            return ""

    page = FakePage()

    class FakePdf:
        pages = [page]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdf_import.pdfplumber, "open", lambda _: FakePdf())
    df = extract_transactions_from_pdf(b"fake")
    assert len(df) == 1
    assert df.iloc[0]["amount"] == pytest.approx(-30.0)
    assert page.calls[0]["vertical_strategy"] == "lines"
    assert page.calls[1]["vertical_strategy"] == "text"


# --- Q&A regression tests -----------------------------------------------------

def test_description_cell_with_number_is_not_an_amount():
    """Regression: 'PAYMENT REF 1234' in a description column used to be
    misread as amount 1234."""
    rows = [
        ["Date", "Description", "Amount"],
        ["01.02.2025", "PAYMENT REF 1234", "-20.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 1
    assert out[0]["amount"] == pytest.approx(-20.0)
    assert out[0]["description"] == "PAYMENT REF 1234"


def test_headerless_description_cell_with_number_is_not_an_amount():
    rows = [
        ["01.02.2025", "PAYMENT REF 1234", "-20.00"],
        ["02.02.2025", "SHOP", "-5.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 2
    assert out[0]["amount"] == pytest.approx(-20.0)
    assert out[1]["amount"] == pytest.approx(-5.0)


def test_iso_date_is_not_parsed_as_amount():
    assert _parse_amount_token("2025-01-02") is None
    rows = parse_text_lines("03.02.2025 TRANSFER 2025-01-02 -10.00")
    assert len(rows) == 1
    assert rows[0]["amount"] == pytest.approx(-10.0)


def test_two_digit_year_pivot():
    assert _parse_date_token("01.02.25") == date(2025, 2, 1)
    assert _parse_date_token("01.02.99") == date(1999, 2, 1)


def test_transaction_split_across_lines_is_joined():
    """Regression: 'date+description' on one line and the bare amount on the
    next used to drop the transaction entirely."""
    rows = parse_text_lines("01.02.2025 LIDL BEOGRAD\n-20.00\n02.02.2025 SHOP -5.00\n")
    assert len(rows) == 2
    assert rows[0]["date"] == date(2025, 2, 1)
    assert rows[0]["amount"] == pytest.approx(-20.0)
    assert "LIDL" in rows[0]["description"]
    assert rows[1]["amount"] == pytest.approx(-5.0)


# --- FIX 1: merchant-name preservation through parse_table_rows --------------

@pytest.mark.parametrize("merchant", [
    "TOTAL ENERGY DRINK",
    "IBAN CAFE",
    "Opening Hours Pub",
    "SUBTOTAL BAKERY",
    "VAT SOLUTIONS",
    "SWIFT FOOD",
])
def test_parse_table_rows_preserves_merchant_names(merchant):
    """Regression: merchant names that match the statement-level _NOISE_RE
    pattern (total/opening/iban/subtotal/vat/swift) used to be replaced by the
    generic "Bank transaction" fallback. The per-cell noise filter was removed;
    only row-level date/amount checks remain."""
    rows = [
        ["Date", "Description", "Amount"],
        ["01.02.2025", merchant, "-45.00"],
    ]
    out = parse_table_rows(rows)
    assert len(out) == 1
    assert out[0]["description"] == merchant
    assert out[0]["amount"] == pytest.approx(-45.0)


# --- FIX 2: page-footer handling in parse_text_lines ------------------------

def test_parse_text_lines_bare_page_number_does_not_complete_pending():
    """A bare page number (e.g. "2" on its own line) is NOT a real amount and
    must not complete a pending transaction. The real amount on the next line
    is the transaction amount."""
    text = "01.02.2025 SUPERMARKET\n2\n120,00\n"
    rows = parse_text_lines(text)
    assert len(rows) == 1
    assert rows[0]["date"] == date(2025, 2, 1)
    assert rows[0]["description"] == "SUPERMARKET"
    assert rows[0]["amount"] == pytest.approx(120.0)


def test_parse_text_lines_noise_line_does_not_lose_pending_transaction():
    """A noise footer line (e.g. "Page 2 of 5") between a dated line and its
    amount must NOT reset/clear the pending transaction — otherwise the whole
    entry is lost and the amount fragment finds nothing to attach to."""
    text = "01.02.2025 SUPERMARKET\nPage 2 of 5\n-50.00\n"
    rows = parse_text_lines(text)
    assert len(rows) == 1
    assert rows[0]["date"] == date(2025, 2, 1)
    assert rows[0]["description"] == "SUPERMARKET"
    assert rows[0]["amount"] == pytest.approx(-50.0)


# --- NJO-137: numbers in the description of a text line ----------------------

@pytest.mark.parametrize("line, amount, description", [
    # Decimals win over a shop number; of two, the last is the balance.
    ("LIDL SRBIJA 0183 -2.350,40", -2350.40, "LIDL SRBIJA 0183"),
    ("MAXI 123 2.350,40", 2350.40, "MAXI 123"),
    ("LIDL 45 1.200,00 97.649,60", 1200.0, "LIDL 45"),
    ("LIDL 1.200,00 97.649,60", 1200.0, "LIDL"),
    ("LIDL 45 1,200.00 97,649.60", 1200.0, "LIDL 45"),
    ("SHOP24 14:35 (20.00) 980.00", -20.0, "SHOP24 14:35"),
    ("V2.0 GAMES 20.00- 980.00", -20.0, "V2.0 GAMES"),
    ("MAXI 123 12.50EUR 980.00EUR", 12.50, "MAXI 123"),
    ("MAXI 123 €12.50 €980.00", 12.50, "MAXI 123"),
    ("MAXI 1.234 2.350,40", 2350.40, "MAXI 1.234"),
    ("-20.00 980.00 CARD 1234", -20.0, "CARD 1234"),
    # A minus marks an amount, also without decimals.
    ("LIDL 0183 -1200", -1200.0, "LIDL 0183"),
    ("LIDL -1200 97.649,60", -1200.0, "LIDL"),
    ("LIDL 0183 \u22121200", -1200.0, "LIDL 0183"),
    # Then a number with a thousands separator.
    ("MAXI 123 1.200", 1200.0, "MAXI 123"),
    ("MAXI 123 1.200 97.649", 1200.0, "MAXI 123"),
    # Only plain whole numbers: the first one, as before.
    ("NETFLIX 1200", 1200.0, "NETFLIX"),
    ("NETFLIX 1200 97649", 1200.0, "NETFLIX"),
])
def test_parse_text_lines_number_in_description(line, amount, description):
    rows = parse_text_lines("01.12.2026 " + line)
    assert [(r["amount"], r["description"]) for r in rows] == [
        (pytest.approx(amount), description)]


# --- NJO-148: a tagged foreign amount or an amount on the next line -----------

@pytest.mark.parametrize("line, amount", [
    ("AMAZON 10,00 EUR 1.172,50 97.649,60", 1172.50),
    ("AMAZON 10,00EUR 1.172,50 97.649,60", 1172.50),
    ("AMAZON 10,00 EUR \u22121.172,50 97.649,60", -1172.50),
    ("AMAZON 10,00 EUR 1.172,50- 97.649,60", -1172.50),
    ("AMAZON 10,00 EUR (1.172,50) 97.649,60", -1172.50),
    ("AMAZON 1.200,00 0,00 97.649,60", 1200.00),
    ("AMAZON -1.200,00 -5,00 97.649,60", -1200.00),
])
def test_text_statement_uses_local_amount_without_taking_credit_fee_or_balance(line, amount):
    rows = parse_text_lines("01.12.2026 " + line)
    assert [(row["amount"], row["description"]) for row in rows] == [(amount, "AMAZON")]


def test_currency_tag_with_only_an_amount_and_balance_keeps_first_amount():
    rows = parse_text_lines("01.12.2026 AMAZON 10,00 EUR 97.649,60")
    assert [row["amount"] for row in rows] == [10.00]


@pytest.mark.parametrize("text, amount, description", [
    ("LIDL 0183\n-2.350,40", -2350.40, "LIDL 0183"),
    ("LIDL 0183\nPage 2 of 5\n-2.350,40", -2350.40, "LIDL 0183"),
    ("LIDL\n-20.00 980.00", -20.00, "LIDL"),
    ("LIDL\n0183 -20.00", -20.00, "LIDL"),
    ("LIDL\n20.00 \u20ac", 20.00, "LIDL"),
    ("LIDL\n\u20ac 20.00", 20.00, "LIDL"),
    ("LIDL\n| -20,00", -20.00, "LIDL"),
    ("LIDL\n|-20,00", -20.00, "LIDL"),
    ("LIDL 0183\n|-20,00", -20.00, "LIDL 0183"),
    ("LIDL\n-20,00|", -20.00, "LIDL"),
    ("LIDL\n-20,00 DR", -20.00, "LIDL"),
    ("LIDL\n20,00 CR", 20.00, "LIDL"),
    ("NETFLIX 1200\nCard reference 1234\n-20.00", -20.00, "NETFLIX 1200"),
    ("LIDL\n- 20,00", -20.00, "LIDL"),
    ("LIDL\n2\n1200", 1200.00, "LIDL"),
    ("NETFLIX 1200\n-20.00", -20.00, "NETFLIX 1200"),
    ("NETFLIX 1200\n980", 1200.00, "NETFLIX"),
    ("NETFLIX 1200", 1200.00, "NETFLIX"),
])
def test_text_statement_prefers_formatted_wrapped_amount_to_dated_integer(text, amount, description):
    rows = parse_text_lines("01.12.2026 " + text)
    assert [(row["amount"], row["description"]) for row in rows] == [(amount, description)]


def test_text_statement_flushes_whole_amount_before_the_next_transaction():
    rows = parse_text_lines("01.12.2026 NETFLIX 1200\n02.12.2026 LIDL -20.00")
    assert [(row["amount"], row["description"]) for row in rows] == [
        (1200.00, "NETFLIX"), (-20.00, "LIDL"),
    ]


# --- NJO-147: a space as thousands separator in a text line -------------------

def _amounts(*lines):
    rows = parse_text_lines("\n".join(lines))
    return [(r["amount"], r["description"]) for r in rows]


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
@pytest.mark.parametrize("line, amount, description", [
    ("LIDL 2 350,40 97 649,60", 2350.40, "LIDL"),
    ("LIDL -2 350,40 97 649,60", -2350.40, "LIDL"),
    ("LIDL -2 350,40", -2350.40, "LIDL"),
    ("LIDL \u22122 350,40", -2350.40, "LIDL"),
    ("LIDL (2 350,40) 97 649,60", -2350.40, "LIDL"),
    ("LIDL 2 350.40 97 649.60", 2350.40, "LIDL"),
    ("LIDL 2 350,40 RSD 97 649,60 RSD", 2350.40, "LIDL RSD RSD"),
    ("LIDL 45 2 350,40 97 649,60", 2350.40, "LIDL 45"),
    ("LIDL 0183 350,40 97 649,60", 350.40, "LIDL 0183"),
    ("LIDL 012 350,40 97 649,60", 350.40, "LIDL 012"),
])
def test_text_line_space_thousands(line, amount, description, space):
    assert _amounts("01.12.2026 " + line.replace(" ", space)) == [
        (pytest.approx(amount), description)]


@pytest.mark.parametrize("other", [
    "02.12.2026 IDEA -20,00 97 649,60",
    "02.12.2026 IDEA -1 200,00",
    "Novo stanje: 97 649,60",
])
def test_text_line_space_thousands_shown_by_another_line(other):
    assert _amounts("01.12.2026 LIDL 2 350,40", other)[0] == (
        pytest.approx(2350.40), "LIDL")


@pytest.mark.parametrize("other", [
    "02.12.2026 IDEA 20,00 97.649,60",
    "02.12.2026 IDEA 20,00 97649,60",
    # The statement gives no sign: the number in front stays a shop number.
    "02.12.2026 IDEA 20,00",
    # One sign for each notation is no clear reason either.
    "02.12.2026 IDEA -1 200,00\n03.12.2026 IDEA 1.200,00",
    # A short date is not an amount in front of a balance.
    "02.12.26 123 350.40",
])
def test_text_line_shop_number_stays_out_of_the_amount(other):
    assert _amounts("01.12.2026 MAXI 123 350,40", other)[0] == (
        pytest.approx(350.40), "MAXI 123")


def test_text_line_dot_thousands_with_comma_decimal_amounts_in_english_notation():
    assert _amounts("01.12.2026 MAXI 123 350.40 97,649.60") == [
        (pytest.approx(350.40), "MAXI 123")]


@pytest.mark.parametrize("newest_first", [False, True])
def test_text_line_balances_tell_a_shop_number_from_thousands(newest_first):
    lines = [
        "01.12.2026 IDEA 50,00 97 649,60",
        "02.12.2026 MAXI 123 350,40 97 299,20",     # 97 649,60 - 350,40
        "03.12.2026 RENT 12 350,40 84 948,80",      # 97 299,20 - 12 350,40
    ]
    expected = [(50.0, "IDEA"), (350.40, "MAXI 123"), (12350.40, "RENT")]
    if newest_first:
        lines.reverse()
        expected.reverse()
    assert _amounts(*lines) == [(pytest.approx(a), d) for a, d in expected]


def test_space_thousands_shown_on_another_page(monkeypatch):
    texts = ["01.12.2026 LIDL 2 350,40", "02.12.2026 IDEA -1 200,00"]

    class Page:
        def __init__(self, text):
            self.text = text

        def extract_tables(self, settings=None):
            return []

        def extract_text(self):
            return self.text

    class Pdf:
        pages = [Page(t) for t in texts]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("pdf_import.pdfplumber.open", lambda _: Pdf())
    df = extract_transactions_from_pdf(b"")
    assert df["amount"].tolist() == [pytest.approx(2350.40), pytest.approx(-1200.0)]


# --- NJO-149: a space as thousands separator in a table cell ------------------

@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
@pytest.mark.parametrize("header", [True, False])
@pytest.mark.parametrize("cell, amount", [
    ("-2 350,40", -2350.40),
    ("\u22122 350,40", -2350.40),
    ("- 2 350,40", -2350.40),
    ("- 20,00", -20.0),
    ("(2 350,40)", -2350.40),
    ("2 350,40-", -2350.40),
    ("2 350,40", 2350.40),
    ("2 350.40", 2350.40),
    ("2 350,40 RSD", 2350.40),
    ("\u20ac 123 350,40", 123350.40),
    ("-2 350", -2350.0),
])
def test_table_cell_space_thousands(cell, amount, header, space):
    rows = [["01.12.2026", "MAXI 123", cell.replace(" ", space)]]
    if header:
        rows.insert(0, ["Datum", "Opis", "Iznos"])
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (pytest.approx(amount), "MAXI 123")]


def test_table_balance_with_space_thousands_is_not_the_amount():
    rows = [
        ["01.12.2026", "LIDL", "-2 350,40", "97 649,60"],
        ["02.12.2026", "IDEA", "-1 200,00", "96 449,60"],
        ["03.12.2026", "MAXI", "-20,00", "96 429,60"],
    ]
    expected = [(pytest.approx(a), d) for a, d in
                [(-2350.40, "LIDL"), (-1200.0, "IDEA"), (-20.0, "MAXI")]]
    for table in (rows, [["Datum", "Opis", "Iznos", "Stanje"]] + rows):
        assert [(r["amount"], r["description"]) for r in parse_table_rows(table)] == expected


def test_table_debit_and_credit_with_space_thousands():
    rows = [
        ["Datum", "Opis", "Duguje", "Potra\u017euje", "Saldo"],
        ["01.12.2026", "RENT", "45 000,00", "", "52 649,60"],
        ["02.12.2026", "SALARY", "", "120 000", "172 649,60"],
    ]
    assert [r["amount"] for r in parse_table_rows(rows)] == pytest.approx([-45000.0, 120000.0])


def test_headerless_reference_number_with_a_space_is_not_the_amount():
    rows = [["01.12.2026", "123 456", "-2 350,40"]]
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (pytest.approx(-2350.40), "123 456")]


def test_table_cell_with_a_line_break():
    rows = [["Datum", "Opis", "Iznos"], ["01.12.2026", "LIDL", "-2\n350,40"],
            ["02.12.2026", "IDEA", "100\n200"]]
    # "100" above "200" is two numbers: the first one is taken, as before.
    assert [r["amount"] for r in parse_table_rows(rows)] == pytest.approx([-2350.40, 100.0])


# --- NJO-152: the minus next to a currency, and the balance without a header --

@pytest.mark.parametrize("header", [True, False])
@pytest.mark.parametrize("cell, amount", [
    ("20,00- RSD", -20.0),
    ("(20,00) RSD", -20.0),
    ("RSD (20,00)", -20.0),
    ("20,00\u2212 RSD", -20.0),
    ("2 350,40- RSD", -2350.40),
    ("(2 350,40) RSD", -2350.40),
    ("RSD (2 350,40)", -2350.40),
    ("(20,00)\u20ac", -20.0),
    ("\u20ac(20,00)", -20.0),
    ("20,00-RSD", -20.0),
    ("(20,00)RSD", -20.0),
    ("RSD(20,00)", -20.0),
    ("(20,00 RSD)", -20.0),
    ("RSD 20,00-", -20.0),
    ("-20,00 RSD", -20.0),
    ("20,00 RSD", 20.0),
])
def test_table_cell_keeps_the_minus_next_to_a_currency(cell, amount, header):
    rows = [["01.12.2026", "LIDL", cell]]
    if header:
        rows.insert(0, ["Datum", "Opis", "Iznos"])
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (pytest.approx(amount), "LIDL")]


def test_headerless_falling_amounts_are_not_the_balance():
    rows = [
        ["01.12.2026", "A", "-20,00", "500,00"],
        ["02.12.2026", "B", "-35,00", "700,00"],
        ["03.12.2026", "C", "-90,00", "610,00"],
    ]
    assert [r["amount"] for r in parse_table_rows(rows)] == pytest.approx([-20.0, -35.0, -90.0])


@pytest.mark.parametrize("header", [["Datum", "Opis", "Iznos"], None])
def test_falling_amounts_without_a_balance_column(header):
    rows = [
        ["01.12.2026", "A", "-20,00"],
        ["02.12.2026", "B", "-35,00"],
        ["03.12.2026", "C", "-90,00"],
    ]
    out = parse_table_rows(([header] if header else []) + rows)
    assert [r["amount"] for r in out] == pytest.approx([-20.0, -35.0, -90.0])


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("header", [["Datum", "Opis", "Raspolo\u017eivo", "Iznos"], None])
def test_balance_in_front_of_the_amount_is_found_by_its_steps(header, newest_first):
    rows = [
        ["01.12.2026", "LIDL", "980,00", "-20,00"],
        ["02.12.2026", "SALARY", "1.480,00", "500,00"],     # 980,00 + 500,00
        ["03.12.2026", "RENT", "1.130,00", "-350,00"],
        ["04.12.2026", "CAFE", "1.120,00", "-10,00"],
    ]
    expected = [-20.0, 500.0, -350.0, -10.0]
    if newest_first:
        rows.reverse()
        expected.reverse()
    out = parse_table_rows(([header] if header else []) + rows)
    assert [r["amount"] for r in out] == pytest.approx(expected)


def test_headerless_opening_balance_row_is_not_a_payment():
    rows = [
        ["01.12.2026", "OPENING", "", "1.000,00"],
        ["02.12.2026", "LIDL", "20,00", "980,00"],
        ["03.12.2026", "SALARY", "500,00", "1.480,00"],
    ]
    assert [r["description"] for r in parse_table_rows(rows)] == ["LIDL", "SALARY"]


# --- NJO-154: a reference number column is not the amount ---------------------

@pytest.mark.parametrize("header", [
    ["Datum", "Broj", "Opis", "Iznos"],
    ["Datum", "Referenca", "Opis", "Iznos"],
    ["Date", "Ref. No", "Description", "Amount"],
    ["Datum", "\u0160ifra", "Opis", "Iznos"],
    ["Datum", "Belegnummer", "Verwendungszweck", "Betrag"],
    ["Datum", "Rb.", "Opis", "Iznos"],
    ["Datum", "Broj", "Opis", "Vrednost"],   # the amount header is not known
    None,
])
@pytest.mark.parametrize("references", [
    ["20981", "20982", "20983"], ["1", "2", "3"], ["7340012", "2340077", "9340001"],
])
def test_table_reference_number_is_not_the_amount(header, references):
    # The amounts only fall, which must not make them the balance.
    rows = [["01.12.2026", references[0], "LIDL", "-20,00"],
            ["02.12.2026", references[1], "IDEA", "-35,00"],
            ["03.12.2026", references[2], "MAXI", "-1.200"]]
    expected = [(-20.0, f"{references[0]} LIDL"), (-35.0, f"{references[1]} IDEA"),
                (-1200.0, f"{references[2]} MAXI")]
    for n in (2, 3):
        table = ([header] if header else []) + rows[:n]
        assert [(r["amount"], r["description"]) for r in parse_table_rows(table)] == expected[:n]


@pytest.mark.parametrize("header", [["Datum", "Opis", "Iznos", "Broj"], None])
def test_table_reference_number_after_the_amount_stays_in_the_description(header):
    rows = [["01.12.2026", "LIDL", "20,00", "20981"],
            ["02.12.2026", "IDEA", "35,00", "20982"],
            ["03.12.2026", "MAXI", "15,00", "20983"]]
    out = parse_table_rows(([header] if header else []) + rows)
    assert [(r["amount"], r["description"]) for r in out] == [
        (20.0, "LIDL 20981"), (35.0, "IDEA 20982"), (15.0, "MAXI 20983")]


def test_headerless_reference_amount_and_balance():
    rows = [["01.12.2026", "7340012", "LIDL", "20,00", "980,00"],
            ["02.12.2026", "2340077", "SALARY", "500,00", "1.480,00"],
            ["03.12.2026", "9340001", "RENT", "350,00", "1.130,00"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [20.0, 500.0, 350.0]


def test_headerless_whole_amount_next_to_amounts_with_decimals():
    rows = [["01.12.2026", "20981", "LIDL", "1200"], ["02.12.2026", "20982", "IDEA", "35,50"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [1200.0, 35.5]


def test_headerless_table_with_only_whole_amounts():
    rows = [["01.12.2026", "LIDL", "1200"], ["02.12.2026", "IDEA", "350"],
            ["03.12.2026", "MAXI", "900"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [1200.0, 350.0, 900.0]


def test_amount_header_wins_over_a_column_with_decimals():
    rows = [["Date", "Rate", "Description", "Amount"],
            ["01.12.2026", "117,25", "LIDL", "1200"], ["02.12.2026", "117,30", "IDEA", "350"]]
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (1200.0, "LIDL"), (350.0, "IDEA")]


def test_row_without_a_value_under_the_amount_header_is_left_out():
    rows = [["Datum", "Broj", "Opis", "Iznos"],
            ["01.12.2026", "20981", "LIDL", "-20,00"], ["02.12.2026", "20982", "INFO", ""]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [-20.0]


def test_amount_header_above_the_wrong_column():
    rows = [["Datum", "Opis", "Iznos", ""],
            ["01.12.2026", "LIDL", "", "-20,00"], ["02.12.2026", "IDEA", "", "-35,00"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [-20.0, -35.0]


def test_only_the_debit_header_is_known():
    rows = [["Datum", "Broj", "Opis", "Zadu\u017eenje", "Odobrenje"],
            ["01.12.2026", "20981", "LIDL", "20,00", ""],
            ["02.12.2026", "20982", "SALARY", "", "500,00"]]
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (-20.0, "20981 LIDL"), (500.0, "20982 SALARY")]


def test_headerless_falling_credit_column_is_not_the_balance():
    rows = [["01.12.2026", "RENT", "1.724,47", "", "91114"],
            ["02.12.2026", "SALARY", "", "3.169,26", "91115"],
            ["03.12.2026", "BONUS", "", "798,37", "91116"],
            ["04.12.2026", "REFUND", "", "424,05", "91117"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == [1724.47, 3169.26, 798.37, 424.05]


@pytest.mark.parametrize("header", [
    ["Datum", "Poziv na broj (zadu\u017eenje)", "Opis", "Iznos"],
    ["Datum", "Poziv na broj zadu\u017eenja", "Opis", "Duguje"],
])
def test_reference_header_with_the_word_debit_is_not_a_debit_column(header):
    rows = [["Broj ra\u010duna", "", "", ""], header,   # "account number" above the table
            ["01.12.2026", "20981", "LIDL", "-20,00"], ["02.12.2026", "20982", "IDEA", "-35,00"]]
    assert [(r["amount"], r["description"]) for r in parse_table_rows(rows)] == [
        (-20.0, "20981 LIDL"), (-35.0, "20982 IDEA")]


@pytest.mark.parametrize("description_header, amount_header", [
    ("Opis", "Iznos uplate / isplate"),
    ("Opis uplate", "Iznos"),
])
def test_payment_words_inside_generic_headers_preserve_column_roles(
        description_header, amount_header):
    rows = [["Datum", description_header, amount_header],
            ["01.03.2026", "Lidl 1234", "-2.350,00"],
            ["02.03.2026", "Plata", "90.000,00"]]
    assert [(r["description"], r["amount"]) for r in parse_table_rows(rows)] == [
        ("Lidl 1234", -2350.0), ("Plata", 90000.0)]


@pytest.mark.parametrize("side_headers, side_values, expected", [
    pytest.param(("Potražuje", "Duguje"), ("0,00", "20,00"), [-20.0], id="debit"),
    pytest.param(("Duguje", "Potražuje"), ("0,00", "500,00"), [500.0], id="credit"),
    pytest.param(("Duguje", "Potražuje"), ("0,00", "0,00"), [], id="only-zero"),
])
def test_table_zero_placeholder_does_not_hide_the_transaction(side_headers, side_values, expected):
    rows = [["Datum", "Opis", *side_headers, "Stanje"],
            ["01.12.2026", "LIDL", *side_values, "1.200,00"]]
    assert [r["amount"] for r in parse_table_rows(rows)] == expected


@pytest.mark.parametrize("header, cells", [
    pytest.param([], ["Info", "0", "20981"], id="headerless-reference"),
    pytest.param(["Date", "Description", "Amount", "Original amount"],
                 ["Info", "0,00", "57,30"], id="secondary-amount"),
    pytest.param(["Date", "Description", "Debit", "Credit", "Original amount"],
                 ["Info", "0,00", "0,00", "57,30"], id="both-sides-zero"),
])
def test_table_zero_does_not_promote_an_unrelated_column(header, cells):
    rows = [header] if header else []
    rows.append(["01.12.2026", *cells])
    assert parse_table_rows(rows) == []


# --- NJO-151: amounts split into cells in borderless PDFs --------------------

def _borderless_pdf(runs_by_row):
    """Place separate text runs on each row without drawing table lines."""
    with pymupdf.open() as document:
        page = document.new_page()
        for index, runs in enumerate(runs_by_row):
            for x, text in runs:
                page.insert_text((x, 72 + 19 * index), text,
                                 fontname="cour", fontsize=10)
        return document.tobytes()


def _borderless_transactions(runs_by_row):
    result = extract_transactions_from_pdf(_borderless_pdf(runs_by_row))
    return result["description"].tolist(), result["amount"].tolist()


@pytest.mark.parametrize(("separator", "header", "right_aligned", "signed"), [
    (" ", True, True, True),
    (" ", False, True, True),
    (" ", True, False, True),
    (".", True, True, True),
    (" ", True, True, False),
    (" ", True, False, False),
])
def test_borderless_table_keeps_amounts_and_merchant_numbers(
    separator, header, right_aligned, signed
):
    merchants = ["LIDL", "IDEA 45", "PLATA", "MAXI 123", "A LONG STORE NAME"]
    amounts = ["-2 350,40", "-1 200,00", "120 000,00", "-10,50", "-9,00"]
    expected = [-2350.40, -1200.00, 120000.00, -10.50, -9.00]
    if not signed:
        amounts = [amount.lstrip("-") for amount in amounts]
        expected = [abs(amount) for amount in expected]
    runs = []
    if header:
        runs.append([(35, "Datum"), (110, "Opis"),
                     (314 if right_aligned else 350, "Iznos")])
    for index, (merchant, amount) in enumerate(zip(merchants, amounts), 1):
        rendered = amount.replace(" ", separator)
        amount_x = 350 - 6 * len(rendered) if right_aligned else 350
        runs.append([(35, f"{index:02d}.12.2026"), (110, merchant),
                     (amount_x, rendered)])

    descriptions, parsed = _borderless_transactions(runs)

    assert descriptions == merchants
    assert parsed == pytest.approx(expected)


@pytest.mark.parametrize(("header", "amounts", "expected"), [
    (True, ["1.123,45", "2.123,45", "3.123,45", "4.123,45", "5.123,45"],
     [1123.45, 2123.45, 3123.45, 4123.45, 5123.45]),
    (True, ["2 350,40", "1 200,00", "120 000,00", "1 500,50", "1 500,00"],
     [2350.40, 1200.00, 120000.00, 1500.50, 1500.00]),
    (False, ["2 350,40", "1 200,00", "120 000,00", "1 500,50", "1 500,00"],
     [2350.40, 1200.00, 120000.00, 1500.50, 1500.00]),
])
def test_borderless_table_with_amount_one_space_after_shop_number(header, amounts, expected):
    # Both right-hand columns share one PDF text run, but the shop number and
    # the amount still occupy separate columns.
    merchants = ["MAXI 123", "LIDL 789", "IDEA 456", "ACME 321", "SHOP 987"]
    runs = [[(35, "Date"), (110, "Shop"), (164, "Amount")]] if header else []
    runs.extend(
        [(35, f"{index:02d}.12.2026"), (110, f"{merchant} {amount}")]
        for index, (merchant, amount) in enumerate(zip(merchants, amounts), 1)
    )

    descriptions, parsed = _borderless_transactions(runs)

    assert descriptions == merchants
    assert parsed == pytest.approx(expected)


@pytest.mark.parametrize("header", [True, False])
def test_borderless_table_with_reference_one_space_before_amount(header):
    references = [2, 1, 4, 3, 7]
    amounts = ["350,40", "200,00", "175,50", "330,10", "777,70"]
    merchants = ["SHOP A", "SHOP B", "SHOP C", "SHOP D", "SHOP E"]
    runs = [[(35, "Date"), (110, "Shop"), (206, "Ref"), (244, "Amount")]] if header else []
    for index, (merchant, reference, amount) in enumerate(zip(merchants, references, amounts), 1):
        runs.append([(35, f"{index:02d}.12.2026"), (110, merchant),
                     (242, f"{reference} "), (256, amount)])

    descriptions, parsed = _borderless_transactions(runs)

    assert descriptions == [f"{merchant} {reference}" for merchant, reference in zip(merchants, references)]
    assert parsed == pytest.approx([350.40, 200.00, 175.50, 330.10, 777.70])


def test_borderless_table_keeps_space_thousands_in_debit_and_credit():
    runs = [[(35, "Date"), (110, "Description"), (310, "Debit"), (420, "Credit")]]
    amounts = ["2 350,40", "120 000,00", "1 200,00", "1 500,00", "50,00", "20,00"]
    merchants = [f"SHOP NUMBER {index}" for index in range(1, len(amounts) + 1)]
    for index, (merchant, amount) in enumerate(zip(merchants, amounts), 1):
        amount_right = 350 if index % 2 else 460
        runs.append([(35, f"{index:02d}.12.2026"), (110, merchant),
                     (amount_right - 6 * len(amount), amount)])

    result = extract_transactions_from_pdf(_borderless_pdf(runs))

    assert result["description"].tolist() == merchants
    assert result["amount"].tolist() == pytest.approx(
        [-2350.40, 120000.00, -1200.00, 1500.00, -50.00, 20.00]
    )
    assert result.attrs["credit_rows"] == (1, 3, 5)


@pytest.mark.parametrize("amount", ["-\u20ac20,00", "- \u20ac20,00", "\u2212\u20ac20,00"])
def test_pdf_amount_keeps_minus_before_currency_symbol(amount):
    assert _parse_amount_token(amount) == pytest.approx(-20.00)
