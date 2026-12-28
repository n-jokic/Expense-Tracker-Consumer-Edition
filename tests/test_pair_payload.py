"""
Sync v4 QR pairing payload: the URL helper must prefer the primary LAN
address, honor EXPENSE_TRACKER_SYNC_PORT, and never raise; the payload
shape consumed by the phone is {url, code, cert}. HTTPS is the default
(NJO-56); cert is the fingerprint that the phone pins.
"""

import hashlib
import json
import ssl

import api


def test_sync_api_url_shape_and_port():
    url = api.sync_api_url()
    assert url.startswith("https://")
    assert url.endswith(":8502") or ":8" in url


def test_sync_api_url_honors_port_override(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_SYNC_PORT", "9900")
    assert api.sync_api_url().endswith(":9900")


def test_sync_api_url_honors_api_port_override(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_API_PORT", "9901")
    assert api.sync_api_url().endswith(":9901")


def test_pair_payload_has_the_fingerprint_of_the_served_certificate(monkeypatch, tmp_path):
    monkeypatch.setenv("EXPENSE_TRACKER_CERT_DIR", str(tmp_path))
    payload = json.loads(json.dumps(api.pairing_payload("ABCD-1234")))
    der = ssl.PEM_cert_to_DER_cert((tmp_path / "cert.pem").read_text())
    assert payload == {"url": api.sync_api_url(), "code": "ABCD-1234",
                       "cert": hashlib.sha256(der).hexdigest()}
    assert api.pairing_payload("EFGH-5678")["cert"] == payload["cert"]  # made once


def test_tls_can_be_turned_off(monkeypatch, tmp_path):
    monkeypatch.setenv("EXPENSE_TRACKER_CERT_DIR", str(tmp_path))
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "0")
    payload = api.pairing_payload("ABCD-1234")
    assert payload["url"].startswith("http://") and set(payload) == {"url", "code"}
    assert list(tmp_path.iterdir()) == []
