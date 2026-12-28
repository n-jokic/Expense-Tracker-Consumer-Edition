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
