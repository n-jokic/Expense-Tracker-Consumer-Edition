"""
Tests for receipt OCR extraction (ocr.py) — Tesseract itself is mocked.
"""

import pandas as pd
import pytest

import ocr
from ocr import extract_amounts, guess_total_amount, guess_merchant, analyze_receipt
from ingestion.receipt import rapidocr_engine


def _rapidocr_unavailable(*_args, **_kwargs):
    raise rapidocr_engine.RapidOCRAvailabilityError("missing")


def _image_bytes(color="white"):
    from io import BytesIO
    from PIL import Image

    output = BytesIO()
    Image.new("RGB", (100, 100), color).save(output, format="PNG")
    return output.getvalue()


def test_extract_amounts_european_format():
    assert extract_amounts("Kafa 1.234,56") == [1234.56]
    assert extract_amounts("Ukupno: 3.500,00 din") == [3500.0]


def test_extract_amounts_us_format():
    assert extract_amounts("Total 1,234.56") == [1234.56]


def test_extract_amounts_plain_decimals():
    assert 12.5 in extract_amounts("item 12.50 item 4.99")


def test_extract_amounts_comma_decimal_without_thousands():
    """Regression: '1234,56' must parse as 1234.56, not 234.56."""
    assert extract_amounts("Ukupno 1234,56") == [1234.56]


def test_extract_amounts_serbian_pure_thousands():
    """Regression: '1.234' / '1.200 din' (dot-thousands, no decimals) used to
    parse as 1.23 / 1.2."""
    assert extract_amounts("ukupno 1.234") == [1234.0]
    assert extract_amounts("ukupno 1.200 din") == [1200.0]


def test_extract_amounts_ignores_dates():
    """Regression: receipt dates like 15.05.2024 must not become amounts."""
    text = "15.05.2024 14:33\nMAXI\nBread 120,00\nTOTAL 120,00"
    amounts = extract_amounts(text)
    assert amounts == [120.0, 120.0]


def test_guess_total_prefers_total_line():
    text = "Market ABC\nBread 120,00\nMilk 180,00\nUKUPNO 300,00"
    assert guess_total_amount(text) == 300.0


def test_guess_total_falls_back_to_largest():
    text = "Market ABC\nBread 120,00\nMilk 180,00"
    assert guess_total_amount(text) == 180.0


def test_guess_merchant_skips_noise():
    text = ("01/02/2025 14:33\n"
            "MAXI SUPERMARKET\n"
            "Bread 120,00\n"
            "TOTAL 120,00")
    assert guess_merchant(text) == "MAXI SUPERMARKET"


def test_analyze_receipt_without_tesseract(monkeypatch):
    def fake_ocr(_):
        return None, "ocr_not_installed"

    monkeypatch.setattr(ocr, "ocr_image", fake_ocr)
    monkeypatch.setattr(rapidocr_engine, "run_rapidocr", _rapidocr_unavailable)
    res = analyze_receipt(_image_bytes())
    assert res["ok"] is False
    assert res["reason"] == "ocr_not_installed"


def test_analyze_receipt_keyword_fallback(monkeypatch):
    def fake_ocr(_):
        return "LIDL 1234\nBread 120,00\nTOTAL 120,00", None

    monkeypatch.setattr(ocr, "ocr_image", fake_ocr)
    monkeypatch.setattr(rapidocr_engine, "run_rapidocr", _rapidocr_unavailable)
    res = analyze_receipt(_image_bytes("ivory"), expenses_df=None)
    assert res["ok"] is True
    assert res["amount"] == 120.0
    assert res["category"] == "Groceries"
    assert res["subcategory"] == "Groceries"
    assert res["subcategory_source"] == "keywords"
    assert res["subcategory_confidence"] is None


def test_analyze_receipt_forwards_injected_local_runner():
    from ingestion.receipt.models import OCRDocument, OCRToken

    seen = []

    def runner(_image, stage="pass1"):
        seen.append(stage)
        return OCRDocument(
            tokens=[OCRToken("LOCAL SHOP", 0.99, ((0, 0),) * 4, 0),
                    OCRToken("TOTAL 12,00", 0.99, ((0, 0),) * 4, 1)],
            width=100, height=100, mean_confidence=0.99,
            engine="InjectedLocal", model_version="local-test-v1",
            preprocessing=stage,
        )

    res = analyze_receipt(_image_bytes("lavender"), ocr_runner=runner,
                          ocr_engine_version="local-test-v1")
    assert res["ok"] is True
    assert res["amount"] == 12.0
    assert res["document"].engine == "InjectedLocal"
    assert seen == ["pass1"]


def test_tesseract_uses_its_killable_subprocess_timeout(monkeypatch):
    import sys
    from types import SimpleNamespace

    seen = {}

    def image_to_string(_image, *, timeout):
        seen["timeout"] = timeout
        raise RuntimeError("timeout")

    fake = SimpleNamespace(
        pytesseract=SimpleNamespace(tesseract_cmd=""),
        image_to_string=image_to_string)
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    monkeypatch.setattr(ocr, "_find_tesseract", lambda: "tesseract")
    assert ocr.ocr_image(_image_bytes()) == (None, "ocr_failed")
    assert seen["timeout"] == ocr._OCR_TIMEOUT_S
