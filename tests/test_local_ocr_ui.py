from ingestion.receipt.ovisocr2_engine import _NoRedirectHandler, validate_ovis_endpoint
from app_pages.settings_ai import (
    LOCAL_OCR_DEFAULT,
    _save_local_ocr_config,
    get_local_ocr_config,
)


def test_local_ocr_defaults_to_packaged_rapidocr():
    config = get_local_ocr_config({})
    assert config["engine"] == LOCAL_OCR_DEFAULT == "rapidocr"
    assert config["model"] == "PP-OCRv6-small"


def test_local_ocr_config_reads_namespaced_settings_json():
    config = get_local_ocr_config({
        "ui_layout": {"receipt_ocr": {
            "engine": "ovisocr2",
            "endpoint": "http://127.0.0.1:8000/v1/chat/completions",
            "model": "ATH-MaaS/OvisOCR2",
        }}
    })
    assert config["engine"] == "ovisocr2"
    assert config["endpoint"].startswith("http://127.0.0.1")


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


def test_local_ocr_save_preserves_other_settings_json(monkeypatch):
    import app_pages.settings_ai as settings_ai

    saved = []
    monkeypatch.setattr(settings_ai.q, "get_settings", lambda _user_id: {
        "ui_layout": {"dashboard": {"order": ["fresh-order"]},
                      "loans": {"collapsed": ["fresh-panel"]}}
    })
    monkeypatch.setattr(settings_ai.q, "save_settings",
                        lambda user_id, updates: saved.append((user_id, updates)))
    _save_local_ocr_config(
        42,
        {"ui_layout": {"dashboard": {"order": ["spend"]}}},
        {"engine": "rapidocr", "model": "PP-OCRv6-small", "endpoint": ""},
    )
    assert saved == [(42, {"ui_layout": {
        "dashboard": {"order": ["fresh-order"]},
        "loans": {"collapsed": ["fresh-panel"]},
        "receipt_ocr": {"engine": "rapidocr", "model": "PP-OCRv6-small", "endpoint": ""},
    }})]


def test_receipt_page_exposes_open_local_scan_and_runtime_metadata():
    from pathlib import Path

    source = Path("app_pages/log_expense.py").read_text(encoding="utf-8")
    assert '"Scan a receipt — local OCR", expanded=True' in source
    assert "_configured_ocr_runner" in source
    assert 'st.caption(f"OCR used: {_ocr_engine} · model {_ocr_model}")' in source
