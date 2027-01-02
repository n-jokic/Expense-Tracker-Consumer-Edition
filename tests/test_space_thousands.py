"""NJO-229: "12 990,00" is 12,990.00 in order emails and receipts. All text is invented."""

import pytest

from ingestion.receipt.line_item_extractor import extract_line_items
from ingestion.receipt.total_extractor import extract_total_candidates
from ocr import guess_total_amount
from services.mail_ingestion import parse_email_text


def _items(text):
    return [(i["description"], i["line_total"], i.get("other_total"))
            for i in extract_line_items(text)]


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
@pytest.mark.parametrize("line, total", [
    ("UKUPNO 12 990,00 RSD", 12990), ("UKUPNO 2 350,40", 2350.4), ("TOTAL 1 234.56", 1234.56),
    ("Ukupno: RSD12 990,00", 12990), ("UKUPNO 123 456,78", 123456.78), ("UKUPNO -990,00", 990),
])
def test_a_total_line(line, total, space):
    line = line.replace(" ", space)
    assert extract_total_candidates(None, "MAXI\nHleb 99,00\n" + line)[0].value == total
    assert guess_total_amount("Hleb 99,00\n" + line) == total


@pytest.mark.parametrize("text, candidate", [
    ("Porudzbina\nUkupno: 12 990,00 RSD", ("Porudzbina", 12990, "RSD", None)),
    ("Porudzbina\nUkupno: 12\u00a0990,00 RSD", ("Porudzbina", 12990, "RSD", None)),
    ("Porudzbina\nUkupno: 12&nbsp;990,00&nbsp;RSD", ("Porudzbina", 12990, "RSD", None)),
    ("Frizider 12 990,00 RSD\nUkupno: 12 990,00 RSD", ("Frizider", 12990, "RSD", None)),
    ("Frizider 12 990,00 RSD", ("Frizider", 12990, "RSD", 990)),
    ("Mleko 2 350,40 RSD\nUkupno: 350,40", ("Mleko 2", 350.4, "RSD", None)),
])
def test_an_order_email(text, candidate):
    [c] = parse_email_text(text)
    assert (c["description"], c["amount"], c["currency"], c["other_amount"]) == candidate


@pytest.mark.parametrize("line, item", [
    # Something in the line shows which reading is right.
    ("Frizider 12 000,00", ("Frizider", 12000, None)),
    ("Frizider: 12 990,00", ("Frizider", 12990, None)),
    ("Frizider RSD 12 990,00", ("Frizider RSD", 12990, None)),
    ("Popust -1 200,50", ("Popust", -1200.5, None)),
    ("Mleko 2 350,40 700,80", ("Mleko 2 350,40", 700.8, None)),
    ("Mleko 350,40 2 700,80", ("Mleko 350,40 2", 700.8, None)),
    ("Mleko 2 x 350,40", ("Mleko", 350.4, None)),
    ("Sto 2 x 1 289,99 2 579,98", ("Sto", 2579.98, None)),
    # Not a thousands space.
    ("Galaxy S24 899,00", ("Galaxy S24", 899, None)),
    ("LG TV-55 899,00", ("LG TV-55", 899, None)),
    ("Sok 012 350,40", ("Sok 012", 350.4, None)),
    ("Mleko 2   350,40", ("Mleko 2", 350.4, None)),
    # Nothing shows it: the larger amount, with the other one to choose.
    ("Mleko 2 350,40", ("Mleko", 2350.4, 350.4)),
    ("Mleko 100,00 2 400,00", ("Mleko 100,00", 2400, 400)),
    ("iPhone X 12 990,00", ("iPhone X", 12990, 990)),
    ("TV 1 234 567,89", ("TV", 1234567.89, 234567.89)),
])
def test_an_item_line(line, item):
    assert _items(line) == [item]


def test_two_pieces_keep_their_quantity():
    [item] = extract_line_items("Mleko 2 x 350,40")
    assert (item["quantity"], item["unit_price"]) == (2, 175.2)
    [item] = extract_line_items("Sto 2 x 1 289,99 2 579,98")
    assert (item["quantity"], item["unit_price"]) == (2, 1289.99)


def test_the_total_shows_which_numbers_belong_together():
    text = "Frizider 12 990,00\nMleko 2 350,40\nPopust -1 000,00\nUKUPNO "
    assert _items(text + "12 340,40") == [
        ("Frizider", 12990, None), ("Mleko 2", 350.4, None), ("Popust", -1000, None)]
    assert _items(text + "14 340,40")[1] == ("Mleko", 2350.4, None)
    # The thousands space of the total can be lost in the scan.
    assert _items(text + "14340,40")[0] == ("Frizider", 12990, None)
    # No reading gives this total.
    assert _items(text + "99,00")[:2] == [("Frizider", 12990, 990), ("Mleko", 2350.4, 350.4)]


def test_an_unclear_amount_is_less_sure():
    [clear] = parse_email_text("Mleko: 2 350,40")
    [unclear] = parse_email_text("Mleko 2 350,40")
    assert unclear["confidence"] < clear["confidence"]
