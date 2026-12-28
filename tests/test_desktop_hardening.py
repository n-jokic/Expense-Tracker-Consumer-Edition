"""NJO-61: small protections of the desktop API that the security check asked for."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
from desktop_client import API, code
from server.desktop.app import app, create_app


def test_api_description_is_not_served(tmp_path):
    # Any other address gives the start page of the desktop UI.
    (tmp_path / "index.html").write_text("<title>Start</title>")
    with TestClient(create_app(assets_root=tmp_path)) as client:
        for path in ("/openapi.json", "/docs", "/redoc"):
            response = client.get(path)
            assert "openapi" not in response.text.lower(), path
            assert "/api/web/v1" not in response.text, path


def test_a_phone_token_is_no_way_into_the_desktop_api(desktop):
    token = db.complete_pairing(db.create_pairing_device(desktop.user_id)[1], "Phone")
    bearer = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as stranger:
        assert code(stranger.get(API + "/me", headers=bearer)) == (401, "UNAUTHENTICATED")
        assert code(stranger.post(API + "/dashboards", headers=bearer, json={
            "name": "x", "definition_json": {}})) == (401, "UNAUTHENTICATED")
    # Next to a session the header changes nothing: the write still needs the CSRF token.
    assert desktop.client.get(API + "/me", headers=bearer).status_code == 200
    assert code(desktop.client.delete(API + "/session", headers=bearer)) == (403, "CSRF_INVALID")


def test_no_api_answer_may_be_cached(desktop):
    for path in ("/me", "/settings", "/activity/history", "/missing"):
        assert desktop.client.get(API + path).headers["cache-control"] == "no-store", path


@pytest.mark.parametrize("host,status", [
    ("127.0.0.1:8123", 200), ("LOCALHOST:8123", 200), ("localhost", 200),
    ("evil.example", 400), ("127.0.0.1.evil.example:8123", 400), ("", 400)])
def test_only_this_computer_is_a_valid_host(host, status):
    with TestClient(app) as client:
        response = client.get("/health", headers={"Host": host})
    assert response.status_code == status
    if status != 200:
        assert response.json()["error"]["code"] == "HOST_INVALID"


def test_setting_column_must_exist(desktop):
    with pytest.raises(ValueError):
        db.atomic_update_setting_json(
            desktop.user_id, "ui_layout=NULL, sent_markers", lambda value: value)
    assert db.atomic_update_setting_json(
        desktop.user_id, "ui_layout", lambda value: {"a": 1}) == {"a": 1}


@pytest.mark.parametrize("path,body", [
    ("/dashboards", {"name": "Board", "definition_json": {"schema_version": 1, "panels": []}}),
    ("/activity/import/apply", {"rows": [{
        "date": date(2026, 1, 5).isoformat(), "description": "Shop", "amount": 5.0,
        "currency": "EUR", "category": "Groceries"}]}),
])
def test_damaged_stored_result_is_an_unknown_outcome(desktop, path, body):
    first = desktop.post(path, body, key="k1")
    assert first.status_code in (200, 201), first.text
    for damaged in ("not-json{", "[]"):
        with db.get_session() as session:
            session.query(db.MutationIdempotency).filter_by(
                actor_id=desktop.user_id, key="k1").one().response_json = damaged
        assert code(desktop.post(path, body, key="k1")) == (409, "IDEMPOTENCY_UNKNOWN_OUTCOME")
