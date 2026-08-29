"""Tests for scanned-PDF OCR fallback and optional document parsing."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from ingestion.documents import pdf_scanned
from ingestion.documents.paddle_document import parse_complex_document
from ingestion.receipt.models import OCRDocument, OCRToken
from ingestion.receipt.service import _tokens_to_text
from ingestion.receipt.total_extractor import extract_total_candidates


def _valid_image_bytes():
    from io import BytesIO
    from PIL import Image
    output = BytesIO()
    Image.new("RGB", (100, 100), "white").save(output, format="PNG")
    return output.getvalue()


def test_ocr_scanned_pdf_combines_page_text_and_structured_tokens(monkeypatch):
    pages = [b"page-one", b"page-two"]
    monkeypatch.setattr(pdf_scanned, "render_pdf_pages", lambda _pdf, dpi=250: pages)

    def fake_analyze(page, **_kwargs):
        page_no = pages.index(page)
        token = OCRToken(
            text=f"TOTAL {page_no + 1}",
            confidence=0.91,
            polygon=((1.0, 2.0), (3.0, 2.0), (3.0, 4.0), (1.0, 4.0)),
            line_id=0,
        )
        return {
            "ok": True,
            "text": token.text,
            "document": OCRDocument(tokens=[token], engine="RapidOCR"),
        }

    monkeypatch.setattr("ingestion.receipt.service.analyze_receipt", fake_analyze)

    text, token_boxes = pdf_scanned.ocr_scanned_pdf(b"pdf")

    assert text == "TOTAL 1\n\nTOTAL 2"
    assert token_boxes == [
        {"page": 0, "text": "TOTAL 1", "confidence": 0.91,
         "polygon": ((1.0, 2.0), (3.0, 2.0), (3.0, 4.0), (1.0, 4.0)), "line_id": 0},
        {"page": 1, "text": "TOTAL 2", "confidence": 0.91,
         "polygon": ((1.0, 2.0), (3.0, 2.0), (3.0, 4.0), (1.0, 4.0)), "line_id": 0},
    ]


def test_ocr_scanned_pdf_returns_empty_when_pages_cannot_render(monkeypatch):
    monkeypatch.setattr(pdf_scanned, "render_pdf_pages", lambda _pdf, dpi=250: [])

    assert pdf_scanned.ocr_scanned_pdf(b"pdf") == ("", [])


def test_pdf_renderer_rejects_unsafe_size_and_dpi():
    assert pdf_scanned.render_pdf_pages(b"pdf", dpi=71) == []
    assert pdf_scanned.render_pdf_pages(b"pdf", dpi=601) == []
    assert pdf_scanned.render_pdf_pages(b"x" * (pdf_scanned.MAX_PDF_BYTES + 1)) == []


def test_complex_parser_is_optional_and_has_stable_result_shape(monkeypatch):
    real_import = __import__("builtins").__import__

    def no_paddle(name, *args, **kwargs):
        if name.startswith("paddleocr") or name.startswith("paddlex"):
            raise ImportError("optional parser absent")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", no_paddle)

    result = parse_complex_document(b"image")

    assert result["ok"] is False
    assert result["engine"] == "paddle-unavailable"
    assert result["markdown"] is None
    assert result["json"] is None


def test_complex_parser_normalizes_paddle_generator(monkeypatch):
    class FakeResult:
        json = {"table": [["Total", "12.00"]]}
        markdown = {"markdown_texts": {"0": "| Total | 12.00 |"}}

    class FakePipeline:
        def predict(self, *, input):
            assert input.endswith(".png")
            yield FakeResult()

    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCRVL=FakePipeline))

    result = parse_complex_document(b"image")

    assert result["ok"] is True
    assert result["engine"] == "PaddleOCR-VL"
    assert result["markdown"] == "| Total | 12.00 |"
    assert result["json"]["pages"][0] == {"table": [["Total", "12.00"]]}


def test_tokens_to_text_groups_two_tokens_same_line_with_space():
    """FIX 1: same-line tokens must be space-joined, not flat newline-joined."""
    doc = OCRDocument(tokens=[
        OCRToken(text="MAXI", confidence=0.9, polygon=((0, 0), (0, 0), (0, 0), (0, 0)), line_id=0),
        OCRToken(text="SUPERMARKET", confidence=0.9, polygon=((0, 0), (0, 0), (0, 0), (0, 0)), line_id=0),
        OCRToken(text="UKUPNO", confidence=0.9, polygon=((0, 0), (0, 0), (0, 0), (0, 0)), line_id=1),
        OCRToken(text="2.340,50", confidence=0.9, polygon=((0, 0), (0, 0), (0, 0), (0, 0)), line_id=2),
    ], engine="RapidOCR")
    text = _tokens_to_text(doc)
    assert text == "MAXI SUPERMARKET\nUKUPNO\n2.340,50"


def test_tokens_to_text_empty_document():
    assert _tokens_to_text(OCRDocument()) == ""


def test_to_compat_dict_merchant_fallback_sets_zero_conf_cand(monkeypatch):
    """FIX 2: when the merchant extractor misses but guess_merchant hits,
    compat['merchant'] is pre-filled AND receipt_result.merchant is a zero-conf
    FieldCandidate so the uncertainty warning fires instead of contradicting it."""
    from ingestion.receipt.models import ReceiptResult
    from ingestion.receipt.service import _to_compat_dict

    # ReceiptResult with no merchant candidate (simulating an extractor miss).
    result = ReceiptResult(merchant=None, document=OCRDocument(engine="test"))

    monkeypatch.setattr("ocr.guess_merchant", lambda _raw: "Lidl", raising=False)

    compat = _to_compat_dict(result.document, "LIDL\nUKUPNO 120,00", result, None, None, None)

    assert compat["merchant"] == "Lidl"
    rr = compat["receipt_result"]
    assert rr.merchant is not None
    assert rr.merchant.value == "Lidl"
    assert rr.merchant.confidence == 0.0
    assert "fallback:guess_merchant" in (rr.merchant.reasons or ())
    # Original receipt_result instance was NOT mutated (frozen-safe replace).
    assert result.merchant is None


def test_receipt_cache_does_not_reuse_user_category_or_mutable_raw_output(monkeypatch):
    """Cached OCR fields are account-independent and isolated per caller."""
    from ingestion.receipt import service
    from ingestion.receipt.models import ReceiptResult

    image = b"same-receipt"
    key = service._image_cache_key(image)
    service._CACHE.clear()
    service._cache_put(key, {
        "ok": True,
        "text": "LIDL\nTOTAL 12,00",
        "amount": 12.0,
        "merchant": "Lidl",
        "category": "Food",
        "subcategory": "Groceries",
        "confidence": 0.99,
        "source": "classifier",
        "model_version": "test",
        "subcategory_confidence": 0.99,
        "subcategory_source": "classifier",
        "receipt_result": ReceiptResult(document=OCRDocument(engine="test")),
    })

    monkeypatch.setattr(
        "forecasting.suggest_category_and_subcategory",
        lambda *_args, **_kwargs: ("Other", "", 0.1, 0.1),
    )

    first = service.analyze_receipt(image, expenses_df=None, user_id="user-a")
    first["text"] = "caller mutation"
    first["receipt_result"].document.engine = "caller mutation"

    second = service.analyze_receipt(image, expenses_df=None, user_id="user-b")

    assert second["text"] == "LIDL\nTOTAL 12,00"
    assert second["receipt_result"].document.engine == "test"
    assert second["category"] is None
    assert second["subcategory"] == ""


def test_receipt_cache_evicts_oldest_entry_at_bound(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    try:
        for index in range(service._CACHE_MAXSIZE + 1):
            service._cache_put(str(index), {"text": str(index)})

        assert len(service._CACHE) == service._CACHE_MAXSIZE
        assert str(0) not in service._CACHE
        assert next(iter(service._CACHE)) == "1"
    finally:
        service._CACHE.clear()


def test_receipt_cache_expires_raw_receipt_data(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    monkeypatch.setattr(service, "monotonic", lambda: 10.0)
    service._cache_put("receipt", {"text": "private"})
    monkeypatch.setattr(
        service, "monotonic",
        lambda: 10.0 + service._CACHE_TTL_SECONDS + 1)
    assert service._cache_get("receipt") is None
    assert "receipt" not in service._CACHE


def test_invalid_receipt_never_reaches_tesseract_fallback(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    called = False

    def fallback(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("fallback must not run")

    monkeypatch.setattr(service, "_tesseract_fallback", fallback)
    result = service.analyze_receipt(b"not an image")
    assert result["reason"] == "invalid_image"
    assert result["error"].startswith("cannot open image:")
    assert "Traceback" not in result["error"]
    assert result["fallback_code"] is None
    assert result["elapsed_ms"] >= 0
    assert result["document"].engine == "rejected"
    assert called is False


def test_primary_unavailable_uses_tesseract_with_stable_fallback_code(monkeypatch):
    from ingestion.receipt import service
    from ingestion.receipt.rapidocr_engine import RapidOCRAvailabilityError

    service._CACHE.clear()
    monkeypatch.setattr(service, "_tesseract_fallback", lambda *_a, **_k: (
        OCRDocument(engine="tesseract"), "TOTAL 12,00", service.ReceiptResult(
            document=OCRDocument(engine="tesseract")), None))
    result = service.analyze_receipt(
        _valid_image_bytes(), ocr_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RapidOCRAvailabilityError("missing")))
    assert result["text"] == "TOTAL 12,00"
    assert result["fallback_code"] == "rapidocr_unavailable"
    assert result["elapsed_ms"] >= 0


def test_primary_inference_failure_uses_tesseract(monkeypatch):
    from ingestion.receipt import service
    from ingestion.receipt.rapidocr_engine import RapidOCRInferenceUnavailableError

    service._CACHE.clear()
    monkeypatch.setattr(service, "_tesseract_fallback", lambda *_a, **_k: (
        OCRDocument(engine="tesseract"), "TOTAL 13,00", service.ReceiptResult(
            document=OCRDocument(engine="tesseract")), None))
    result = service.analyze_receipt(
        _valid_image_bytes(), ocr_runner=lambda *_a, **_k: (_ for _ in ()).throw(
            RapidOCRInferenceUnavailableError("inference")))
    assert result["amount"] == 13.0
    assert result["fallback_code"] == "rapidocr_inference_unavailable"


def test_empty_successful_primary_result_does_not_use_tesseract(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    monkeypatch.setattr(service, "_tesseract_fallback",
                        lambda *_a, **_k: pytest.fail("successful empty OCR must not fall back"))
    result = service.analyze_receipt(
        _valid_image_bytes(),
        ocr_runner=lambda *_a, **_k: OCRDocument(engine="RapidOCR"))
    assert result["ok"] is False
    assert result["text"] == ""
    assert result["fallback_code"] is None
    assert result["elapsed_ms"] >= 0


def test_cached_availability_race_raises_typed_error(monkeypatch):
    from ingestion.receipt import rapidocr_engine

    class RaceLock:
        def __enter__(self):
            rapidocr_engine._RAPID_CACHE = False

        def __exit__(self, *_args):
            return False

    rapidocr_engine._RAPID_CACHE = None
    monkeypatch.setattr(rapidocr_engine, "_RAPID_LOCK", RaceLock())
    with pytest.raises(rapidocr_engine.RapidOCRAvailabilityError):
        rapidocr_engine._get_rapid_engine()
    rapidocr_engine._RAPID_CACHE = None


def test_rapidocr_constructor_import_failure_is_typed(monkeypatch):
    import sys
    from ingestion.receipt import rapidocr_engine

    def unavailable_constructor(**_kwargs):
        raise ImportError("runtime dependency missing")

    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(
        RapidOCR=unavailable_constructor))
    monkeypatch.setattr(rapidocr_engine, "_RAPID_CACHE", None)
    with pytest.raises(rapidocr_engine.RapidOCRAvailabilityError):
        rapidocr_engine._get_rapid_engine()
    rapidocr_engine._RAPID_CACHE = None


def test_rapidocr_constructor_type_error_remains_visible(monkeypatch):
    import sys
    from ingestion.receipt import rapidocr_engine

    def broken_constructor(**_kwargs):
        raise TypeError("constructor bug")

    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(
        RapidOCR=broken_constructor))
    monkeypatch.setattr(rapidocr_engine, "_RAPID_CACHE", None)
    with pytest.raises(TypeError, match="constructor bug"):
        rapidocr_engine._get_rapid_engine()
    rapidocr_engine._RAPID_CACHE = None


def test_injected_runner_does_not_read_or_write_ocr_cache(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    calls = 0

    def runner(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return OCRDocument(engine="injected", mean_confidence=.99)

    image = _valid_image_bytes()
    key = service._image_cache_key(image)
    service._cache_put(key, {"text": "production cache"})
    service.analyze_receipt(image, ocr_runner=runner)
    service.analyze_receipt(image, ocr_runner=runner)

    assert calls == 4
    assert service._cache_get(key)["text"] == "production cache"


def test_typed_pass2_failure_uses_tesseract(monkeypatch):
    from ingestion.receipt import service
    from ingestion.receipt.rapidocr_engine import RapidOCRInferenceUnavailableError

    service._CACHE.clear()
    calls = 0

    def runner(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return OCRDocument(engine="RapidOCR", mean_confidence=0.1)
        raise RapidOCRInferenceUnavailableError("inference")

    monkeypatch.setattr(service, "_tesseract_fallback", lambda *_a, **_k: (
        OCRDocument(engine="tesseract"), "TOTAL 14,00", service.ReceiptResult(
            document=OCRDocument(engine="tesseract")), None))
    result = service.analyze_receipt(_valid_image_bytes(), ocr_runner=runner)
    assert result["amount"] == 14.0
    assert result["fallback_code"] == "rapidocr_inference_unavailable"


def test_generic_pass2_failure_propagates_without_fallback(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    calls = 0

    def runner(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return OCRDocument(engine="RapidOCR", mean_confidence=0.1)
        raise RuntimeError("pass2 exploded")

    monkeypatch.setattr(service, "_tesseract_fallback",
                        lambda *_a, **_k: pytest.fail("generic pass2 errors must propagate"))
    with pytest.raises(RuntimeError, match="pass2 exploded"):
        service.analyze_receipt(_valid_image_bytes(), ocr_runner=runner)


def test_unexpected_primary_parser_failure_is_visible_without_fallback(monkeypatch):
    from ingestion.receipt import service

    service._CACHE.clear()
    monkeypatch.setattr(service, "_build_receipt_result", lambda *_a, **_k: (_ for _ in ()).throw(
        RuntimeError("parser exploded")))
    fallback_called = False

    def fallback(*_a, **_k):
        nonlocal fallback_called
        fallback_called = True
        raise AssertionError("unexpected parser failure must not fall back")

    monkeypatch.setattr(service, "_tesseract_fallback", fallback)
    with pytest.raises(RuntimeError, match="parser exploded"):
        service.analyze_receipt(
            _valid_image_bytes(), ocr_runner=lambda *_a, **_k: OCRDocument(
                engine="RapidOCR", mean_confidence=0.99))
    assert fallback_called is False


def test_rapidocr_singleton_initializes_once_across_threads(monkeypatch):
    import sys
    import time
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from ingestion.receipt import rapidocr_engine

    calls = 0
    engine = object()

    def factory():
        nonlocal calls
        calls += 1
        time.sleep(0.01)
        return engine

    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(RapidOCR=factory))
    monkeypatch.setattr(rapidocr_engine, "_RAPID_CACHE", None)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _index: rapidocr_engine._get_rapid_engine(), range(8)))
    assert calls == 1
    assert all(result is engine for result in results)
    rapidocr_engine._RAPID_CACHE = None


def test_receipt_backends_share_document_shape_and_separate_cache_identity():
    from ingestion.receipt import service
    from ingestion.receipt.models import OCRDocument, OCRToken
    from pathlib import Path

    image = (Path(__file__).parent / "fixtures" / "receipts" /
             "clean-rsd-latin.jpg").read_bytes()

    def runner(text):
        def run(_image, stage):
            return OCRDocument(
                tokens=[OCRToken(text=text, confidence=.99,
                                 polygon=((0, 0),) * 4, line_id=0),
                        OCRToken(text="TOTAL 12,00", confidence=.99,
                                 polygon=((0, 0),) * 4, line_id=1)],
                mean_confidence=.99, engine="fake", model_version=text,
                preprocessing=stage)
        return run

    service._CACHE.clear()
    first = service.analyze_receipt(
        image, ocr_runner=runner("LIDL"), ocr_engine_version="fake-lidl")
    second = service.analyze_receipt(
        image, ocr_runner=runner("TESCO"), ocr_engine_version="fake-tesco")
    assert first["document"].model_version == "LIDL"
    assert second["document"].model_version == "TESCO"
    assert first["text"] != second["text"]


def test_rapidocr_current_output_shape_preserves_boxes_and_real_lines(monkeypatch):
    import sys
    from types import SimpleNamespace
    from PIL import Image
    from ingestion.receipt import rapidocr_engine

    output = SimpleNamespace(
        boxes=[[(0, 0), (20, 0), (20, 10), (0, 10)],
               [(30, 1), (50, 1), (50, 11), (30, 11)],
               [(0, 30), (20, 30), (20, 40), (0, 40)]],
        txts=("TOTAL", "12,00", "THANKS"), scores=(.9, .95, .8))
    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(
        RapidOCR=lambda: lambda _array: output))
    monkeypatch.setattr(rapidocr_engine, "_RAPID_CACHE", None)
    document = rapidocr_engine.run_rapidocr(Image.new("RGB", (100, 100)))
    assert [token.text for token in document.tokens] == ["TOTAL", "12,00", "THANKS"]
    assert [token.line_id for token in document.tokens] == [0, 0, 1]
    assert document.mean_confidence == pytest.approx(.883333, rel=1e-4)
    rapidocr_engine._RAPID_CACHE = None


def test_token_text_separates_iso_date_glued_to_time():
    from ingestion.receipt.models import OCRDocument, OCRToken
    from ingestion.receipt.service import _tokens_to_text

    document = OCRDocument(tokens=[OCRToken(
        text="2026-08-1714:32", confidence=.9,
        polygon=((0, 0),) * 4, line_id=0)])
    assert _tokens_to_text(document) == "2026-08-17 14:32"


def test_ovis_adapter_is_loopback_only_and_returns_shared_shape(monkeypatch):
    import json
    from PIL import Image
    from ingestion.receipt.ovisocr2_engine import run_ovisocr2

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def read(self):
            return json.dumps({"choices": [{"message": {
                "content": "Lidl\nTOTAL 12,00"}}]}).encode()

    monkeypatch.setattr("ingestion.receipt.ovisocr2_engine.urlopen",
                        lambda request, timeout: Response())
    document = run_ovisocr2(Image.new("RGB", (100, 100)))
    assert document.engine == "OvisOCR2"
    assert [token.text for token in document.tokens] == ["Lidl", "TOTAL 12,00"]
    with pytest.raises(ValueError, match="loopback"):
        run_ovisocr2(Image.new("RGB", (100, 100)),
                     endpoint="https://example.com/v1/chat/completions")


@pytest.mark.parametrize(
    "raw_text, expected",
    [
        # Repro 1 (date phantom): a date on the same line as the total must not
        # leak a phantom amount (e.g. 31.12) that outranks the real total.
        ("31.12.2024 Total 120,00", 120.0),
        ("15.05.2024\nBread 120,00\nTOTAL 120,00", 120.0),
        ("01.05.2024\nTOTAL 120,00", 120.0),
        # Repro 2 (cash/change penalty +1 boost abuse): the real total (190)
        # must beat a cash amount (200) even when 200 is the largest amount.
        ("Total 190,00 Cash 200,00 Change 10,00", 190.0),
        ("Total 190,00 RSD Cash 200,00 Change 10,00", 190.0),
        # Repro 3 (adjacent-line boost abuse): an unpenalized item (250) on the
        # line above TOTAL must not outrank the real total (190) on its line.
        ("Bread 250,00\nTOTAL 190,00 TAX 15,00", 190.0),
        # Sanity: plain total line, currency, total below items, keyword-less.
        ("TOTAL 120,00", 120.0),
        ("UKUPNO 120,00 RSD", 120.0),
        ("MARKET ABC\nBread 120,00\nMilk 80,00\nTOTAL 200,00", 200.0),
        ("Bread 120,00\nMilk 80,00", 120.0),
        # Serbian thousands separator (dot groups) must not truncate to decimals
        # (regression for _AMT_RE decimal-group defect).
        ("UKUPNO 1.234", 1234.0),
        ("UKUPNO 5.000", 5000.0),
        ("Total 1.200", 1200.0),
    ],
)
def test_extract_total_candidates_true_total_wins(raw_text, expected):
    """The real total must be the top-scoring candidate across all scoring fixes."""
    candidates = extract_total_candidates(OCRDocument(), raw_text=raw_text)
    assert candidates and candidates[0].value == expected, (
        f"raw_text={raw_text!r}: expected {expected}, got "
        f"{candidates[0].value if candidates else None} "
        f"(reasons={candidates[0].reasons if candidates else None})"
    )


@pytest.mark.parametrize(
    "raw_text",
    [
        # Dates must be stripped so phantom amounts never enter the pool.
        "15.05.2024 Total 120,00",
        "01.05.2024\nBread 120,00\nTotal 120,00",
    ],
)
def test_extract_total_candidates_no_date_phantoms(raw_text):
    """No phantom amount (e.g. 31.12 / 1.05 / 2024) may appear as a candidate."""
    candidates = extract_total_candidates(OCRDocument(), raw_text=raw_text)
    phantom_values = {1.05, 31.12, 15.05, 2024.0, 15.0, 1.2, 202.0}
    for c in candidates:
        assert c.value not in phantom_values, (
            f"raw_text={raw_text!r}: phantom candidate {c.value} leaked into pool"
        )


def test_extract_total_candidates_thousands_not_truncated():
    """Serbian dot-thousands round totals parse as integers, not decimals."""
    candidates = extract_total_candidates(OCRDocument(), raw_text="UKUPNO 1.234")
    assert candidates and candidates[0].value == 1234.0
    candidates = extract_total_candidates(OCRDocument(), raw_text="UKUPNO 5.000")
    assert candidates and candidates[0].value == 5000.0
