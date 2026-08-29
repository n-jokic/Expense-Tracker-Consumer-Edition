from ingestion.receipt.ovisocr2_engine import _NoRedirectHandler, validate_ovis_endpoint
def test_ovis_endpoint_is_http_loopback_without_credentials():
    for endpoint in (
        "http://127.0.0.1:8000/v1/chat/completions",
        "http://localhost:8000/v1/chat/completions",
        "http://[::1]:8000/v1/chat/completions",
    ):
        assert validate_ovis_endpoint(endpoint) is True

    for endpoint in (
        "https://127.0.0.1:8000/v1/chat/completions",
        "http://192.168.1.10:8000/v1/chat/completions",
        "http://user:pass@127.0.0.1:8000/v1/chat/completions",
    ):
        assert validate_ovis_endpoint(endpoint) is False


def test_ovis_client_does_not_follow_redirects():
    assert _NoRedirectHandler().redirect_request(None, None, 302, "found", {},
                                                  "https://example.com") is None


def test_receipt_page_uses_service_owned_ocr_policy():
    from pathlib import Path

    source = Path("app_pages/log_expense.py").read_text(encoding="utf-8")
    assert '"Scan a receipt — local OCR", expanded=True' in source
    assert "from ingestion.receipt.service import analyze_receipt" in source
    assert "_configured_ocr_runner" not in source
    assert "ocr_runner=" not in source
    assert '"Receipt OCR engine"' not in source
    assert "OvisOCR2" not in source
    assert 'st.caption(f"OCR used: {_ocr_engine} · model {_ocr_model}")' in source
    assert "OCR fallback used:" in source
