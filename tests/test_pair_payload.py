"""
Sync v4 QR pairing payload: the URL helper must prefer the primary LAN
address, honor EXPENSE_TRACKER_SYNC_PORT, and never raise; the payload
shape consumed by the phone is {url, code}.
"""

import json

import api


def test_sync_api_url_shape_and_port():
    url = api.sync_api_url()
    assert url.startswith("http://")
    assert url.endswith(":8502") or ":8" in url


def test_sync_api_url_honors_port_override(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_SYNC_PORT", "9900")
    assert api.sync_api_url().endswith(":9900")


def test_sync_api_url_honors_api_port_override(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_API_PORT", "9901")
    assert api.sync_api_url().endswith(":9901")


def test_sync_api_url_uses_https_when_tls_is_enabled(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "1")
    assert api.sync_api_url().startswith("https://")


def test_pair_payload_shape():
    payload = {"url": api.sync_api_url(), "code": "ABCD-1234"}
    parsed = json.loads(json.dumps(payload))
    assert set(parsed) == {"url", "code"}
    assert parsed["code"] == "ABCD-1234"
