"""The currency of a statement or an order email is never guessed (NJO-194)."""

import pymupdf
import pytest

import db
from pdf_import import find_statement_currency
from plan_client import signed_in
from services.bank_import_commands import preview_bank_import
from services.mail_ingestion import parse_email_text


@pytest.fixture
def user_id():
    with signed_in("import_currency", "/api/web/v1/activity") as client:
        db.save_settings(client.user_id, {"currency_rates": {"EUR": 1.0, "RSD": 117.2}})
        yield client.user_id


def _preview(user_id, text, currency=None):
    result = preview_bank_import(user_id, "s.csv", text.encode(), statement_currency=currency)
    return result, [row["currency"] for row in result["rows"]]


def _pdf(*lines):
    with pymupdf.open() as document:
        page = document.new_page()
        for i, line in enumerate(lines):
            page.insert_text((36, 50 + 20 * i), line)
        return document.tobytes()


@pytest.mark.parametrize("title, currency, source, amount_eur", [
    ("Izvod po tekucem racunu u RSD", "RSD", "text", 21.33),
    ("Valuta racuna: RSD", "RSD", "text", 21.33),
    ("Izvod broj 1", "EUR", "unknown", 2500),
])
def test_pdf_currency(user_id, title, currency, source, amount_eur):
    # A day far in the past has no stored rate, so the rate above is used.
    content = _pdf(title, "15.01.2010 MAXI -2.500,00")
    result = preview_bank_import(user_id, "s.pdf", content)
    assert (result["statement_currency"], result["currency_source"]) == (currency, source)
    assert result["rows"][0]["currency"] == currency
    assert result["rows"][0]["amount_eur"] == pytest.approx(amount_eur, abs=0.01)

    chosen = preview_bank_import(user_id, "s.pdf", content, statement_currency="USD")
    assert (chosen["rows"][0]["currency"], chosen["currency_source"]) == ("USD", "user")


@pytest.mark.parametrize("text, currency", [
    ("Datum Opis Isplata (RSD) Uplata (RSD) Stanje (RSD)", "RSD"),
    ("Datum Opis Iznos din.", "RSD"),
    ("Datum Opis Iznos Stanje\nRSD RSD", "RSD"),
    ("Извод по динарском рачуну", "RSD"),
    ("Valuta:\nEUR", "EUR"),
    ("Account currency: eur", "EUR"),
    ("Betrag in €", "EUR"),
    ("Tekuci racun 160-123-45 RSD", "RSD"),
    ("Izvod u RSD za period 01.01.2027 - 31.01.2027", "RSD"),
    ("Stanje na dan 31.12.2026 1.000,00\nValuta: RSD", "RSD"),
    ("Valuta: RSD\nOriginalna valuta EUR", "RSD"),
    ("Valuta: RSD\nDepoziti po racunu su osigurani do 50.000 EUR", "RSD"),
    # Two codes, or none that belongs to the whole statement.
    ("Valuta: RSD\nDevizni racun EUR", None),
    ("15.01.2027 MAXI 2.350,40\nValuta: EUR", None),
    ("Valuta: RSD\n15.01.2027 MAXI 2.350,40\nDevizni racun EUR", None),
    ("15.01.2027 Prenos na devizni racun EUR\n2.350,40", None),
    ("Account holder: RON SMITH", None),
    ("15.01.2027 AMAZON 20,00 EUR 2.344,00", None),
    ("Stanje na racunu 100,00 EUR", None),
    ("RSD", None),
    ("", None),
])
def test_currency_in_statement_text(text, currency):
    assert find_statement_currency(text) == currency


@pytest.mark.parametrize("text, currencies, source", [
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-2350,40;RSD\n", ["RSD"], "column"),
    ("Datum;Valuta;Opis;Iznos\n15.01.2027;din;MAXI;-2350,40\n", ["RSD"], "column"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-20,00;RSD\n16.01.2027;AMAZON;-20,00;EUR\n",
     ["RSD", "EUR"], "column"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-20,00;RSD\n16.01.2027;IKEA;-20,00;SEK\n",
     ["RSD", "SEK"], "column"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-20,00;RSD\n16.01.2027;IDEA;-20,00;\n",
     ["RSD", "RSD"], "column"),
    ("Datum;Opis;Iznos (RSD)\n15.01.2027;MAXI;-2350,40\n", ["RSD"], "text"),
    ("Datum;Opis;Iznos u RSD;Originalna valuta\n15.01.2027;AMAZON;-2350,40;EUR\n", ["RSD"], "text"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-20,00;SEK\n", ["SEK"], "column"),
    ("Date;Description;Amount;Account currency;Currency\n15.01.2027;MAXI;-20,00;EUR;RSD\n",
     ["RSD"], "column"),
    ("Date;Description;Amount;Account currency;Card currency\n15.01.2027;MAXI;-20,00;EUR;RSD\n",
     ["USD"], "unknown"),
    # Not the currency of the amount.
    ("Datum;Opis;Iznos;Originalna valuta\n15.01.2027;AMAZON;-2350,40;EUR\n", ["USD"], "unknown"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;MAXI;-2350,40;16.01.2027\n", ["USD"], "unknown"),
    ("Datum;Opis;Isplata;Uplata;Stanje\n15.01.2027;MAXI;2350,40;;100,00\n", ["USD"], "unknown"),
    ("Datum;Opis;Iznos;Valuta\n15.01.2027;A;-20,00;RSD\n16.01.2027;B;-20,00;EUR\n17.01.2027;C;-2,00;\n",
     ["RSD", "EUR", "USD"], "unknown"),
])
def test_csv_currency(user_id, text, currencies, source):
    db.save_settings(user_id, {"default_currency": "USD"})
    result, found = _preview(user_id, text)
    assert (found, result["currency_source"]) == (currencies, source)
    assert result["rows"][0]["description"] in ("MAXI", "AMAZON", "A")
    assert str(result["rows"][0]["date"]) == "2027-01-15"
    assert result["counts"]["unreadable"] == 0
    if source == "unknown":
        result, found = _preview(user_id, text, "CHF")
        assert found == ["CHF" if c == "USD" else c for c in currencies]
        assert result["currency_source"] == "user"


def test_revolut_file_keeps_both_currencies(user_id):
    header = "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"
    result, found = _preview(
        user_id, header + "CARD,Current,2027-01-15,2027-01-15,Lidl,-5.00,0,EUR,COMPLETED,1\n"
        "CARD,Current,2027-01-16,2027-01-16,Maxi,-500.00,0,RSD,COMPLETED,1\n")
    assert (found, result["currency_source"]) == (["EUR", "RSD"], "column")


@pytest.mark.parametrize("text, amount, currency", [
    ("Porudzbina\nUkupno: 12.990,00 RSD", 12990, "RSD"),
    ("Porudzbina\nUkupno: 12.990,00 RSD (110,84 EUR)", 12990, "RSD"),
    ("Order\nTotal: €24.90\nFree shipping over €50.00 today", 24.9, "EUR"),
    ("Order\nTotal&nbsp;24.90&nbsp;&euro;", 24.9, "EUR"),
    ("Order\nYou saved EUR 3.00 today\nTotal 24.90", 24.9, "EUR"),
    ("Order\nTotal £24.90", 24.9, "GBP"),
    ("Comanda din 12.01.2027\nTotal 99,00 lei", 99, "RON"),
    # Not clear.
    ("Order\nTotal 24.90", 24.9, None),
    ("Hello Ron\nTotal 24.90", 24.9, None),
    ("Comanda din luna ianuarie\nTotal 99,00", 99, None),
    ("Order\nTotal C$24.90\nAbout €16.00 today", 24.9, None),
    ("Order\nTotal 24.90 SEK\nAbout €2.20 today", 24.9, None),
    ("Order\nTotal 24.90\nNow 1.00 EUR or 1.10 USD today", 24.9, None),
])
def test_email_currency(text, amount, currency):
    found = {c["amount"]: c["currency"] for c in parse_email_text(text)}
    assert found[amount] == currency
