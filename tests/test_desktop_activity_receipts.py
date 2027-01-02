"""5A-2 — desktop receipt-review backend (OCR analyze + line-item save).

Bare-app FastAPI tests: the route module is registered on a stub app with a
stub principal and a stub CSRF dependency that mirrors server/desktop/app.py
(here the header gate is what proves enforcement). Envelope codes are read from
response.json()["detail"]["code"] as in test_desktop_activity_mutations.py.

OCR is never invoked: analyze tests monkeypatch the module-level wrapper in
server.desktop.activity_receipts; one light wiring test asserts the wrapper
delegates to ingestion.receipt.service.analyze_receipt with the user's
expenses frame and default_currency.
"""

import json
from datetime import date

import pandas as pd
import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import db
from auth import hash_password
from ingestion.receipt.models import FieldCandidate, OCRDocument, ReceiptResult

PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-receipt-bytes"
CSRF = {"X-CSRF-Token": "test-token"}
MAX_RECEIPT_BYTES = 20 * 1024 * 1024

RECEIPT_TEXT = ("BILLA\nMleko 2 x 1,10 2,20\nKava 1,50\nUKUPNO 3,70\n"
                + "padding " * 100)

ITEMS_PAYLOAD = {
    "items": [
        {"date": "2026-09-01", "description": "Mleko", "amount": 2.2,
         "currency": "EUR", "category": "Food & Dining",
         "subcategory": "Groceries", "notes": "Billa"},
        {"date": "2026-09-01", "description": "Kava", "amount": 1.5,
         "currency": "EUR", "category": "Food & Dining",
         "subcategory": "Groceries", "notes": "Billa"},
    ],
    "source_total": 3.7,  # stated total in the BATCH currency (EUR here)
}


def _user(suffix: str) -> int:
    username = f"receipt_api_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    from server.desktop.activity_receipts import register_activity_receipt_routes
    register_activity_receipt_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _stub_ocr_result(**overrides) -> dict:
    """A service-shaped analyze_receipt result (never touches real OCR)."""
    document = OCRDocument(engine="rapidocr", model_version="test-model",
                           mean_confidence=0.9)
    receipt_result = ReceiptResult(
        merchant=FieldCandidate(value="Billa", confidence=0.92),
        total=FieldCandidate(value=3.7, confidence=0.95),
        date=FieldCandidate(value=date(2026, 9, 1), confidence=0.9),
        currency=FieldCandidate(value="EUR", confidence=0.88),
        alternatives={"total": [FieldCandidate(value=21.5, confidence=0.4)]},
        document=document)
    result = {
        "ok": True, "text": RECEIPT_TEXT, "amount": 3.7, "merchant": "Billa",
        "category": "Food & Dining", "subcategory": "Groceries",
        "confidence": 0.91, "reason": None, "fallback_code": None,
        "receipt_result": receipt_result, "document": document,
    }
    result.update(overrides)
    return result


def _stub_wrapper(monkeypatch, result: dict) -> dict:
    from server.desktop import activity_receipts
    calls: list[dict] = []

    def fake_run_analyze(image_bytes, expenses_df=None, *, user_id=None,
                         default_currency="EUR"):
        calls.append({"image": image_bytes, "frame": expenses_df,
                      "user_id": user_id, "default_currency": default_currency})
        return result

    monkeypatch.setattr(activity_receipts, "_run_analyze", fake_run_analyze)
    return calls


def _analyze(client: TestClient, body=PNG_BYTES, content_type="image/png"):
    return client.post("/api/web/v1/activity/receipts/analyze", headers=CSRF,
                       files={"image": ("receipt.png", body, content_type)})


def _save_items(client: TestClient, payload=None, key="items-1",
                csrf=True, overrides=None):
    body = json.loads(json.dumps(payload or ITEMS_PAYLOAD))
    body.update(overrides or {})
    headers = dict(CSRF) if csrf else {}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/web/v1/activity/receipts/items",
                       headers=headers, json=body)


# ── POST /activity/receipts/analyze ──────────────────────────────────────────

def test_analyze_rejects_unsupported_image_type(monkeypatch):
    db.init_db()
    user_id = _user("type")
    calls = _stub_wrapper(monkeypatch, _stub_ocr_result())
    try:
        with _client(user_id) as client:
            gif = _analyze(client, b"GIF89a", "image/gif")
            pdf = _analyze(client, b"%PDF-1.4", "application/pdf")
        assert gif.status_code == 415
        assert gif.json()["detail"]["code"] == "RECEIPT_UNSUPPORTED_TYPE"
        assert pdf.status_code == 415
        assert calls == []  # the OCR wrapper was never reached
    finally:
        db.delete_user_account(user_id)


def test_analyze_rejects_oversize_image(monkeypatch):
    db.init_db()
    user_id = _user("size")
    calls = _stub_wrapper(monkeypatch, _stub_ocr_result())
    try:
        with _client(user_id) as client:
            response = _analyze(client, b"x" * (MAX_RECEIPT_BYTES + 1))
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "RECEIPT_TOO_LARGE"
        assert calls == []
    finally:
        db.delete_user_account(user_id)


def test_analyze_rejects_empty_image(monkeypatch):
    db.init_db()
    user_id = _user("empty")
    calls = _stub_wrapper(monkeypatch, _stub_ocr_result())
    try:
        with _client(user_id) as client:
            response = _analyze(client, b"")
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "INVALID_IMAGE"
        assert calls == []
    finally:
        db.delete_user_account(user_id)


def test_analyze_maps_invalid_image_service_outcome(monkeypatch):
    db.init_db()
    user_id = _user("invalid")
    calls = _stub_wrapper(monkeypatch, {
        "ok": False, "reason": "invalid_image", "error": "not a decodable image",
        "text": None, "amount": None, "merchant": None, "category": None,
        "subcategory": "", "confidence": 0.0, "fallback_code": None,
        "receipt_result": ReceiptResult(document=OCRDocument()),
        "document": OCRDocument(engine="rejected"),
    })
    try:
        with _client(user_id) as client:
            response = _analyze(client)
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "INVALID_IMAGE"
        assert len(calls) == 1
    finally:
        db.delete_user_account(user_id)


def test_analyze_maps_ocr_unavailable_outcomes(monkeypatch):
    db.init_db()
    user_id = _user("ocr-missing")
    for reason in ("ocr_not_installed", "ocr_failed"):
        calls = _stub_wrapper(monkeypatch, {
            "ok": False, "reason": reason, "error": None, "text": None,
            "amount": None, "merchant": None, "category": None,
            "subcategory": "", "confidence": 0.0, "fallback_code": None,
            "receipt_result": ReceiptResult(document=OCRDocument()),
            "document": OCRDocument(engine="tesseract-unavailable"),
        })
        try:
            with _client(user_id) as client:
                response = _analyze(client)
            assert response.status_code == 503
            detail = response.json()["detail"]
            assert detail["code"] == "RECEIPT_OCR_UNAVAILABLE"
            assert detail["details"]["reason"] == reason
        finally:
            db.delete_user_account(user_id)


def test_analyze_happy_path_returns_fields_items_and_truncated_text(monkeypatch):
    db.init_db()
    user_id = _user("happy")
    _stub_wrapper(monkeypatch, _stub_ocr_result())
    try:
        with _client(user_id) as client:
            response = _analyze(client)
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["engine"] == "rapidocr"
        assert body["fallback_code"] is None
        fields = body["fields"]
        assert fields["amount"]["value"] == 3.7
        assert fields["amount"]["missing"] is False
        assert fields["amount"]["confidence"] > 0.9
        assert fields["amount"]["alternatives"] == [21.5]
        assert fields["description"]["value"] == "Billa"
        assert fields["date"]["value"] == "2026-09-01"
        assert fields["currency"]["value"] == "EUR"
        assert fields["category"]["value"] == "Food & Dining"
        assert fields["subcategory"]["value"] == "Groceries"
        assert fields["notes"]["missing"] is True
        assert len(body["raw_text"]) == 500  # truncated, never the full text
        assert body["line_items"] == [
            {"description": "Mleko", "qty": 2, "unit_price": 1.1,
             "line_total": 2.2},
            {"description": "Kava", "qty": 1, "unit_price": 1.5,
             "line_total": 1.5},
        ]
        assert body["total_stated"] == 3.7
        assert body["reconcile_delta"] == 0.0
        assert body["warnings"] == []
    finally:
        db.delete_user_account(user_id)


def test_an_unclear_item_amount_gives_a_warning():
    """NJO-229: "Mleko 2 350,40" can be 2,350.40 or 2 pieces at 350.40."""
    from server.desktop import activity_receipts

    body = activity_receipts._analyze_response({"ok": True, "text": "Mleko 2 350,40"}, "EUR")
    assert body.line_items[0].line_total == 2350.4
    assert "Mleko: 2350.40 can also be 350.40. Check this row." in body.warnings


def test_analyze_survives_missing_fields_with_warnings(monkeypatch):
    db.init_db()
    user_id = _user("sparse")
    document = OCRDocument(engine="tesseract", mean_confidence=0.3)
    _stub_wrapper(monkeypatch, {
        "ok": True, "text": "", "amount": None, "merchant": None,
        "category": None, "subcategory": "", "confidence": 0.0,
        "reason": None, "fallback_code": "rapidocr_unavailable",
        "receipt_result": ReceiptResult(document=document),
        "document": document,
    })
    try:
        with _client(user_id) as client:
            response = _analyze(client)
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["engine"] == "tesseract"
        assert body["fallback_code"] == "rapidocr_unavailable"
        for field in ("date", "amount", "description", "currency"):
            assert body["fields"][field]["missing"] is True
        assert body["line_items"] == []
        assert body["total_stated"] is None
        assert body["reconcile_delta"] is None
        assert body["warnings"]  # fallback + missing-field guidance present
    finally:
        db.delete_user_account(user_id)


def test_analyze_wrapper_is_wired_to_the_receipt_service(monkeypatch):
    from ingestion.receipt import service as receipt_service
    from server.desktop import activity_receipts

    db.init_db()
    user_id = _user("wiring")
    db.save_settings(user_id, {"default_currency": "USD"})
    seen: dict = {}

    def fake_service_analyze(image_bytes, expenses_df=None, user_id=None,
                             user_locale=None, default_currency="EUR", **kw):
        seen.update(image=image_bytes, frame=expenses_df, user_id=user_id,
                    default_currency=default_currency)
        return {"ok": False, "reason": "ocr_not_installed"}

    monkeypatch.setattr(receipt_service, "analyze_receipt", fake_service_analyze)
    try:
        with _client(user_id) as client:
            response = _analyze(client)
        assert response.status_code == 503  # stub's reason drives the mapping
        assert seen["image"] == PNG_BYTES
        assert isinstance(seen["frame"], pd.DataFrame)
        assert seen["user_id"] == user_id
        assert seen["default_currency"] == "USD"
    finally:
        monkeypatch.undo()
        db.delete_user_account(user_id)


# ── POST /activity/receipts/items ────────────────────────────────────────────

def test_items_enforce_csrf():
    db.init_db()
    user_id = _user("csrf")
    try:
        with _client(user_id) as client:
            response = _save_items(client, csrf=False)
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "CSRF_INVALID"
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_items_require_idempotency_key():
    db.init_db()
    user_id = _user("no-key")
    try:
        with _client(user_id) as client:
            response = _save_items(client, key=None)
        # 400: missing required header (harmonized with activity_import.py),
        # NOT a 422 — that stays reserved for body-validation failures.
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_items_save_writes_rows_revision_and_bulk_audit():
    db.init_db()
    user_id = _user("save")
    try:
        with _client(user_id) as client:
            response = _save_items(client, key="items-save-1")
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert body["revision"] == db.get_data_revision(user_id)
        assert len(body["affected_ids"]) == 2
        assert body["message"]

        frame = db.get_expenses(user_id)
        assert len(frame) == 2
        assert set(frame["description"]) == {"Mleko", "Kava"}
        assert set(frame["amount_eur"]) == {2.2, 1.5}
        assert set(frame["currency"]) == {"EUR"}
        assert (frame["suggest_source"] == "ocr").all()
        assert frame["notes"].str.contains(
            r"\[receipt total 3\.70\]").all()

        audits = db.get_audit_log(user_id)
        bulk = audits[audits["action"] == "BULK_CREATE"]
        assert len(bulk) == 1
        details = json.loads(bulk.iloc[0]["details"] or "{}")
        assert details["source"] == "receipt_review"
        assert details["items"] == 2
        assert details["source_total_eur"] == 3.7
    finally:
        db.delete_user_account(user_id)


def test_items_reject_unknown_currency_without_writing():
    db.init_db()
    user_id = _user("currency")
    try:
        with _client(user_id) as client:
            response = _save_items(
                client, key="items-xxx",
                overrides={"items": [
                    dict(ITEMS_PAYLOAD["items"][0], currency="XXX"),
                    dict(ITEMS_PAYLOAD["items"][1], currency="XXX"),
                ]})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "UNSUPPORTED_CURRENCY"
        assert detail["details"]["currency"] == "XXX"
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_items_reject_total_mismatch_without_writing():
    db.init_db()
    user_id = _user("mismatch")
    try:
        with _client(user_id) as client:
            response = _save_items(client, key="items-mismatch",
                                   overrides={"source_total": 9.99})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "RECEIPT_TOTAL_MISMATCH"
        # pinned details shape: EUR-space comparison (EUR receipt here)
        assert set(detail["details"].keys()) == {
            "delta", "computed_total_eur", "source_total_eur"}
        assert detail["details"]["computed_total_eur"] == 3.7
        assert detail["details"]["source_total_eur"] == 9.99
        assert detail["details"]["delta"] == 6.29
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_items_chf_receipt_consistent_rows_pass_without_override():
    """Non-EUR receipts compare rows vs stated total in the RECEIPT
    currency (CHF here): 12 + 8 = 20 CHF stated → 200, no override."""
    db.init_db()
    user_id = _user("chf")
    db.save_settings(user_id, {"currency_rates": {"CHF": 2.0}})  # 2 CHF/EUR
    payload = {
        "items": [
            {"date": "2026-09-01", "description": "Brot", "amount": 12.0,
             "currency": "CHF", "category": "Food & Dining",
             "subcategory": "Groceries", "notes": "Migros"},
            {"date": "2026-09-01", "description": "Kase", "amount": 8.0,
             "currency": "CHF", "category": "Food & Dining",
             "subcategory": "Groceries", "notes": "Migros"},
        ],
        "source_total": 20.0,  # CHF, exactly the row sum
    }
    try:
        with _client(user_id) as client:
            response = _save_items(client, payload=payload, key="items-chf-1")
        assert response.status_code == 200
        assert response.json()["changed"] is True
        frame = db.get_expenses(user_id)
        assert set(frame["amount_eur"]) == {6.0, 4.0}  # converted at 2.0
        assert set(frame["currency"]) == {"CHF"}
        # audit + notes keep the EUR value of the stated total
        assert frame["notes"].str.contains(
            r"\[receipt total 10\.00\]").all()
        audits = db.get_audit_log(user_id)
        details = json.loads(
            audits[audits["action"] == "BULK_CREATE"].iloc[0]["details"])
        assert details["source_total_eur"] == 10.0
    finally:
        db.delete_user_account(user_id)


def test_items_override_total_mismatch_proceeds():
    db.init_db()
    user_id = _user("override")
    try:
        with _client(user_id) as client:
            response = _save_items(
                client, key="items-override",
                overrides={"source_total": 9.99,
                           "override_total_mismatch": True})
        assert response.status_code == 200
        assert len(db.get_expenses(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


def test_items_idempotency_replays_and_rejects_key_reuse():
    db.init_db()
    user_id = _user("idem")
    try:
        with _client(user_id) as client:
            first = _save_items(client, key="items-idem-1")
            replay = _save_items(client, key="items-idem-1")
            reuse = _save_items(client, key="items-idem-1",
                                overrides={"source_total": 5.0})
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert reuse.status_code == 409
        assert reuse.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert len(db.get_expenses(user_id)) == 2  # no duplicate rows
    finally:
        db.delete_user_account(user_id)


def test_items_reject_oversized_batch():
    db.init_db()
    user_id = _user("toomany")
    too_many = [dict(ITEMS_PAYLOAD["items"][0], description=f"item {i}")
                for i in range(101)]  # one past the 100-item transport cap
    try:
        with _client(user_id) as client:
            response = _save_items(
                client, key="items-many",
                overrides={"items": too_many, "source_total": None})
        assert response.status_code == 422
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── Idempotency lifecycle guarantees (service-owned) ─────────────────────────

def _seed_unfinished_claim(user_id: int, key: str, payload: dict) -> None:
    """Simulate the crash window: a durable claim whose cached result never
    got stored (response_json stays the '{}' default)."""
    from services import receipt_commands as rc
    with db.get_session() as session:
        db._claim_idempotency(session, user_id, rc.OPERATION, key,
                              rc.request_hash(payload))


def test_items_unfinished_claim_reports_unknown_outcome():
    db.init_db()
    user_id = _user("crash")
    # hash fidelity: seed the EXACT client payload shape the route hashes
    # (items incl. defaults, source_total in the batch currency, override
    # flag) so the retry matches the claim's request_hash.
    payload = json.loads(json.dumps(ITEMS_PAYLOAD))
    payload["override_total_mismatch"] = False
    _seed_unfinished_claim(user_id, "items-crash-1", payload)
    try:
        with _client(user_id) as client:
            response = _save_items(client, payload=payload,
                                   key="items-crash-1")
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert "NEW key" in detail["message"]
        assert db.get_expenses(user_id).empty  # never double-written
    finally:
        db.delete_user_account(user_id)


def test_items_release_claim_when_save_fails_unexpectedly(monkeypatch):
    db.init_db()
    user_id = _user("runtime")

    def exploding_save(*args, **kwargs):
        raise RuntimeError("injected disk failure")

    monkeypatch.setattr("services.commands.save_receipt_items",
                        exploding_save)
    try:
        with _client(user_id) as client:
            with pytest.raises(RuntimeError):
                _save_items(client, key="items-runtime-1")
        monkeypatch.undo()
        # the claim was released → the SAME key succeeds on the clean retry
        with _client(user_id) as client:
            recovered = _save_items(client, key="items-runtime-1")
        assert recovered.status_code == 200
        assert len(db.get_expenses(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


def test_analyze_enforces_csrf(monkeypatch):
    db.init_db()
    user_id = _user("csrf-analyze")
    _stub_wrapper(monkeypatch, _stub_ocr_result())
    try:
        with _client(user_id) as client:
            response = client.post("/api/web/v1/activity/receipts/analyze",
                                   files={"image": ("receipt.png", PNG_BYTES,
                                                    "image/png")})
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "CSRF_INVALID"
    finally:
        db.delete_user_account(user_id)


def test_items_replay_survives_fx_rate_change():
    db.init_db()
    user_id = _user("fx")
    db.save_settings(user_id, {"currency_rates": {"USD": 1.1}})
    payload = {
        "items": [
            {"date": "2026-09-01", "description": "Mleko", "amount": 2.2,
             "currency": "USD", "category": "Food & Dining",
             "subcategory": "Groceries", "notes": "Billa"},
            {"date": "2026-09-01", "description": "Kava", "amount": 1.5,
             "currency": "USD", "category": "Food & Dining",
             "subcategory": "Groceries", "notes": "Billa"},
        ],
        # stated total in the RECEIPT currency: rows 2.2 + 1.5 = 3.7 USD —
        # internally consistent at ANY rate, so only a true replay can
        # distinguish this attempt from a fresh re-save
        "source_total": 3.7,
    }
    try:
        with _client(user_id) as client:
            first = _save_items(client, payload=payload, key="items-fx-1")
            db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
            replay = _save_items(client, payload=payload, key="items-fx-1")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()  # stored response, byte-equal
        frame = db.get_expenses(user_id)
        assert len(frame) == 2  # exactly one receipt's rows, no re-save
        assert set(frame["amount_eur"]) == {2.0, 1.36}  # ORIGINAL FX conversion
    finally:
        db.delete_user_account(user_id)


def test_items_validation_failure_does_not_burn_key():
    db.init_db()
    user_id = _user("burn")
    try:
        with _client(user_id) as client:
            rejected = _save_items(client, key="items-burn-1",
                                   overrides={"source_total": 9.99})
            assert rejected.status_code == 422
            assert (rejected.json()["detail"]["code"]
                    == "RECEIPT_TOTAL_MISMATCH")
            # same key, corrected payload → accepted (nothing was claimed)
            fixed = _save_items(client, key="items-burn-1")
        assert fixed.status_code == 200
        assert len(db.get_expenses(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


def test_items_accepts_twelve_line_receipt():
    db.init_db()
    user_id = _user("dozen")
    items = [{"date": "2026-09-01", "description": f"item {i}",
              "amount": 1.0, "currency": "EUR", "category": "Food & Dining",
              "subcategory": "Groceries", "notes": "Billa"}
             for i in range(12)]
    try:
        with _client(user_id) as client:
            response = _save_items(
                client, key="items-dozen",
                overrides={"items": items, "source_total": 12.0})
        assert response.status_code == 200
        body = response.json()
        assert len(body["affected_ids"]) == 12
        assert body["message"] == "Saved 12 items from this receipt."
        assert len(db.get_expenses(user_id)) == 12
    finally:
        db.delete_user_account(user_id)


# ── Atomicity of the revision bump (audit probe regression) ──────────────────

def test_items_bump_failure_rolls_back_rows_and_releases_claim(monkeypatch):
    db.init_db()
    user_id = _user("bump")

    def exploding_bump(*args, **kwargs):
        raise RuntimeError("injected revision failure")

    monkeypatch.setattr("db.bump_data_revision", exploding_bump)
    from services import receipt_commands as rc
    try:
        with _client(user_id) as client:
            with pytest.raises(RuntimeError):
                _save_items(client, key="items-bump-1")
        monkeypatch.undo()
        # NOTHING committed: the bump failed inside the write transaction
        assert db.get_expenses(user_id).empty
        audits = db.get_audit_log(user_id)
        assert audits[audits["action"] == "BULK_CREATE"].empty
        with db.get_session() as session:
            marker = session.query(db.MutationIdempotency).filter(
                db.MutationIdempotency.actor_id == user_id,
                db.MutationIdempotency.key == "items-bump-1").first()
        assert marker is None  # claim released — retry with SAME key is safe
        with _client(user_id) as client:
            recovered = _save_items(client, key="items-bump-1")
        assert recovered.status_code == 200
        assert len(db.get_expenses(user_id)) == 2  # exactly one receipt
    finally:
        db.delete_user_account(user_id)


# ── Consistent amount/currency/amount_eur triple for non-EUR receipts ───────

RON_PAYLOAD = {
    "items": [
        {"date": "2026-09-01", "description": "Pâine", "amount": 10.0,
         "currency": "RON", "category": "Food & Dining",
         "subcategory": "Groceries", "notes": "Profi"},
        {"date": "2026-09-01", "description": "Lapte", "amount": 5.0,
         "currency": "RON", "category": "Food & Dining",
         "subcategory": "Groceries", "notes": "Profi"},
    ],
    "source_total": 15.0,  # RON stated, equals the row sum
}


def test_items_store_consistent_native_triple_for_non_eur():
    db.init_db()
    user_id = _user("ron")
    db.save_settings(user_id, {"currency_rates": {"RON": 5.0}})  # 5 RON/EUR
    try:
        with _client(user_id) as client:
            response = _save_items(client, payload=RON_PAYLOAD,
                                   key="items-ron-1")
        assert response.status_code == 200
        frame = db.get_expenses(user_id).set_index("description")
        # the stored triple is (amount=native, currency=RON, amount_eur=EUR)
        assert (frame.loc["Pâine", "amount"],
                frame.loc["Pâine", "currency"],
                frame.loc["Pâine", "amount_eur"]) == (10.0, "RON", 2.0)
        assert (frame.loc["Lapte", "amount"],
                frame.loc["Lapte", "currency"],
                frame.loc["Lapte", "amount_eur"]) == (5.0, "RON", 1.0)
    finally:
        db.delete_user_account(user_id)


def test_sync_recompute_keeps_consistent_non_eur_triple():
    """SYNC PIN: sync_core recomputes amount_eur from amount/currency on any
    later amount/currency edit — a receipt triple saved here must survive
    that recompute UNCHANGED (no silent divergence)."""
    from domain.money import get_rates
    from sync_core import _recompute_derived_eur

    db.init_db()
    user_id = _user("syncpin")
    db.save_settings(user_id, {"currency_rates": {"RON": 5.0}})
    try:
        with _client(user_id) as client:
            response = _save_items(client, payload=RON_PAYLOAD,
                                   key="items-ron-sync")
        assert response.status_code == 200
        row = db.get_expenses(user_id).set_index("description").loc["Pâine"]
        rates = get_rates({"currency_rates": {"RON": 5.0}})

        consistent = {"amount": float(row["amount"]),
                      "currency": str(row["currency"]),
                      "amount_eur": float(row["amount_eur"])}
        _recompute_derived_eur("expenses", dict(consistent), rates)
        assert consistent["amount_eur"] == float(row["amount_eur"])  # unchanged

        poisoned = {"amount": float(row["amount"]),
                    "currency": str(row["currency"]),
                    "amount_eur": 999.0}
        _recompute_derived_eur("expenses", poisoned, rates)
        assert poisoned["amount_eur"] == float(row["amount_eur"])  # converges
    finally:
        db.delete_user_account(user_id)
