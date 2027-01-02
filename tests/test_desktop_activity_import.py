"""Desktop web API tests for bank import + categorization suggestions.

Follows the bare-app conventions of tests/test_desktop_activity_mutations.py:
a minimal FastAPI app, stub principals, real users created via db.create_user
and removed in finally, and error envelopes read as
response.json()["detail"]["code"] (the envelope handlers live in the real
app, not in these bare apps).
"""

from datetime import date

import pandas as pd
import pymupdf
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import db
import forecasting
from auth import hash_password
from domain.errors import validation_error as _validation_error
from fastapi.exceptions import RequestValidationError
from services import bank_import_commands as bic
from server.desktop.activity_import import register_activity_import_routes

REVOLUT_CSV = (
    "Started Date,Description,Amount,Currency\n"
    "2026-01-15,LIDL Shop,-23.50,EUR\n"
    "2026-01-16,UBER TRIP,-9.20,EUR\n"
)

GENERIC_SEMICOLON_CSV = (
    "Date;Payee;Value;Currency\n"
    "15/02/2026;Shell;-21,60;USD\n"
    "16/02/2026;Lidl;-10,50;EUR\n"
)

MIXED_SIGN_CSV = (
    "Started Date,Description,Amount,Currency\n"
    "2026-01-15,LIDL Shop,-23.50,EUR\n"
    "2026-01-16,Salary,+100.00,EUR\n"
)

NONFINITE_AMOUNT_CSV = (
    "Started Date,Description,Amount,Currency\n"
    "2026-01-15,INF SHOP,inf,EUR\n"
    "2026-01-16,BIG ROW,1e400,EUR\n"
    "2026-01-17,LIDL Shop,-23.50,EUR\n"
)

SERIAL_DATE_MIXED_CSV = (
    "Date,Payee,Value,Currency\n"
    "46037,LIDL,-23.50,EUR\n"
    "2026-01-20,KFC LUNCH,-31.00,EUR\n"
)

SERIAL_DATE_ONLY_CSV = (
    "Date,Payee,Value,Currency\n"
    "46037,LIDL,-23.50,EUR\n"
    "46038,KFC,-31.00,EUR\n"
)


def _user(suffix: str) -> int:
    username = f"activity_import_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int, *, csrf_enforced: bool = False) -> TestClient:
    app = FastAPI()
    # Same envelope handler the real desktop app registers, so body-validation
    # failures surface as the project error envelope (not FastAPI's default,
    # which echoes the raw `input` value and cannot serialize NaN).
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict:
        return {"user_id": user_id}

    if csrf_enforced:
        def require_csrf(request: Request) -> dict:
            if request.headers.get("X-CSRF-Token") != "token-ok":
                raise HTTPException(
                    status_code=403,
                    detail={"code": "CSRF_INVALID",
                            "message": "CSRF token is missing or invalid"})
            return web_current_user()
    else:
        require_csrf = web_current_user

    register_activity_import_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _keyword_suggest(desc: str):
    """Stub mirroring forecasting's keyword-only outcome (conf below threshold)."""
    from services.bank_import_commands import categorize_expense
    cat, sub = categorize_expense(desc)
    return cat, sub, 0.0, 0.0


@pytest.fixture()
def keyword_only(monkeypatch):
    """Force the keyword fallback by breaking the classifier path."""
    monkeypatch.setattr(
        forecasting, "suggest_category_and_subcategory",
        lambda *a, **k: (_ for _ in ()).throw(ImportError("no classifier in tests")))


def _classifier_stub(cat: str, sub: str, conf: float, sub_conf: float):
    def _fake(expenses_df, text, *args, **kwargs):
        return cat, sub, conf, sub_conf
    return _fake


# ── POST /activity/import/parse ───────────────────────────────────────────────

def test_parse_revolut_csv_builds_preview_without_writing(keyword_only):
    db.init_db()
    user_id = _user("parse_revolut")
    try:
        revision_before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.csv", REVOLUT_CSV.encode(), "text/csv")})
        assert response.status_code == 200
        body = response.json()
        assert body["format"] == "revolut"
        assert body["statement_currency"] == "EUR"
        assert body["unknown_currencies"] == []
        assert body["counts"]["total"] == 2
        first = body["rows"][0]
        assert first["date"] == "2026-01-15"
        assert first["description"] == "LIDL Shop"
        assert first["amount"] == pytest.approx(23.5)
        assert first["currency"] == "EUR"
        assert first["amount_eur"] == pytest.approx(23.5)
        assert first["duplicate"] is False
        assert first["issues"] == []
        # Keyword suggestion for LIDL (classifier unavailable -> keyword source).
        assert first["suggestion"]["source"] == "keywords"
        assert first["suggestion"]["category"] == "Groceries"
        assert first["suggestion"]["subcategory"] == "Groceries"
        assert first["suggestion"]["confidence"] is None
        # Pure read: nothing written.
        assert db.get_expenses(user_id).empty
        assert db.get_data_revision(user_id) == revision_before
    finally:
        db.delete_user_account(user_id)


def test_parse_generic_semicolon_csv_with_locale_numbers_and_usd(keyword_only):
    db.init_db()
    user_id = _user("parse_generic")
    db.save_settings(user_id, {"currency_rates": {"USD": 1.08}})
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("export.csv", GENERIC_SEMICOLON_CSV.encode(), "text/csv")})
        assert response.status_code == 200
        body = response.json()
        assert body["format"] == "generic"
        shell, lidl = body["rows"][0], body["rows"][1]
        assert shell["date"] == "2026-02-15"
        assert shell["amount"] == pytest.approx(21.6)
        assert shell["currency"] == "USD"
        assert shell["amount_eur"] == pytest.approx(20.0)  # 21.6 / 1.08, server-side
        assert lidl["amount_eur"] == pytest.approx(10.5)
    finally:
        db.delete_user_account(user_id)


def test_parse_invert_sign_selects_the_expense_sign(keyword_only):
    db.init_db()
    user_id = _user("parse_invert")
    try:
        with _client(user_id) as client:
            plain = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("mixed.csv", MIXED_SIGN_CSV.encode(), "text/csv")})
            inverted = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("mixed.csv", MIXED_SIGN_CSV.encode(), "text/csv")},
                data={"invert_sign": "true"})
        assert plain.status_code == inverted.status_code == 200
        assert [r["description"] for r in plain.json()["rows"]] == ["LIDL Shop"]
        assert [r["description"] for r in inverted.json()["rows"]] == ["Salary"]
        assert inverted.json()["rows"][0]["amount"] == pytest.approx(100.0)
        assert inverted.json()["invert_sign"] is True
    finally:
        db.delete_user_account(user_id)


def test_parse_flags_unknown_currency_instead_of_1to1(keyword_only):
    db.init_db()
    user_id = _user("parse_unknown_cur")
    csv_bytes = (
        "Started Date,Description,Amount,Currency\n"
        "2026-01-15,WEIRD MARKET,-12.00,XYZ\n"
    ).encode()
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("weird.csv", csv_bytes, "text/csv")})
        assert response.status_code == 200
        row = response.json()["rows"][0]
        assert row["currency"] == "XYZ"
        assert row["amount_eur"] is None  # never silently converted 1:1
        assert row["issues"]
        assert "XYZ" in response.json()["unknown_currencies"]
        assert response.json()["counts"]["invalid"] == 1
    finally:
        db.delete_user_account(user_id)


def test_parse_marks_one_row_per_existing_expense(keyword_only):
    db.init_db()
    user_id = _user("parse_dup")
    db.add_expense(user_id, {
        "date": date(2026, 1, 15), "category": "Groceries",
        "subcategory": "Groceries", "description": "lidl shop",
        "amount": 23.5, "currency": "EUR", "amount_eur": 23.5,
        "notes": "seeded",
    })
    csv_bytes = (
        "Started Date,Description,Amount,Currency\n"
        "2026-01-15,LIDL Shop,-23.50,EUR\n"
        "2026-01-20,KFC LUNCH,-31.00,EUR\n"
        "2026-01-15,LIDL Shop,-23.50,EUR\n"
    ).encode()
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("dups.csv", csv_bytes, "text/csv")})
        assert response.status_code == 200
        rows = response.json()["rows"]
        assert [r["duplicate"] for r in rows] == [True, False, False]
        assert response.json()["counts"]["duplicate"] == 1
    finally:
        db.delete_user_account(user_id)


def test_parse_pdf_via_monkeypatched_extractor(keyword_only, monkeypatch):
    db.init_db()
    user_id = _user("parse_pdf")
    pdf_rows = pd.DataFrame({
        "date": [date(2026, 3, 1), date(2026, 3, 2)],
        "description": ["NETFLIX.COM", "SALARY"],
        "amount": [-12.99, 900.0],
        "currency": ["EUR", "EUR"],
    })

    def fake_extract(pdf_bytes):
        assert isinstance(pdf_bytes, bytes)
        return pdf_rows.copy()

    def empty_extract(pdf_bytes):
        return pd.DataFrame(columns=["date", "description", "amount", "currency"])

    import pdf_import
    monkeypatch.setattr(pdf_import, "extract_transactions_from_pdf", fake_extract)
    try:
        with _client(user_id) as client:
            ok = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.pdf", b"%PDF-1.4 fake", "application/pdf")})
    finally:
        db.delete_user_account(user_id)
    assert ok.status_code == 200
    body = ok.json()
    assert body["format"] == "pdf"
    assert len(body["rows"]) == 1  # credits are not importable expenses
    assert body["rows"][0]["description"] == "NETFLIX.COM"
    assert body["rows"][0]["amount_eur"] == pytest.approx(12.99)

    user_id2 = _user("parse_pdf_empty")
    try:
        monkeypatch.setattr(pdf_import, "extract_transactions_from_pdf", empty_extract)
        with _client(user_id2) as client:
            empty = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("broken.pdf", b"%PDF-1.4 junk", "application/pdf")})
        assert empty.status_code == 400
        assert empty.json()["detail"]["code"] == "IMPORT_FILE_INVALID"
    finally:
        db.delete_user_account(user_id2)



@pytest.mark.parametrize("tables, signed_amounts, expenses, incoming", [
    pytest.param(
        [[["Datum", "Opis", "Isplata", "Uplata"],
          ["01.03.2026", "Lidl", "2.350,00", ""],
          ["02.03.2026", "Plata", "", "90.000,00"]]],
        [-2350.0, 90000.0], [("Lidl", 2350.0)], 1, id="serbian-debit-and-credit",
    ),
    pytest.param(
        [[["Date", "Description", "Debit", "Credit"],
          ["02.03.2026", "Salary", "", "90000.00"]]],
        [90000.0], [], 1, id="incoming-only",
    ),
    pytest.param(
        [[["Datum", "Opis", "Iznos"],
          ["01.03.2026", "Lidl", "2.350,00"],
          ["02.03.2026", "Maxi", "1.500,00"]]],
        [2350.0, 1500.0], [("Lidl", 2350.0), ("Maxi", 1500.0)], 0,
        id="unsigned-expenses",
    ),
    pytest.param(
        [[["Datum", "Opis", "Iznos"],
          ["01.03.2026", "Lidl", "2.350,00"]],
         [["Date", "Description", "Debit", "Credit"],
          ["02.03.2026", "Salary", "", "90000.00"]]],
        [2350.0, 90000.0], [("Lidl", 2350.0)], 1, id="mixed-page-directions",
    ),
])
def test_pdf_import_preview_respects_table_direction(
        tables, signed_amounts, expenses, incoming):
    from pdf_import import parse_table_rows

    assert [row["amount"] for table in tables
            for row in parse_table_rows(table)] == signed_amounts
    with pymupdf.open() as pdf:
        for table in tables:
            page = pdf.new_page()
            right = 40 + 110 * len(table[0])
            bottom = 40 + 24 * len(table)
            for x in range(40, right + 1, 110):
                page.draw_line((x, 40), (x, bottom))
            for y in range(40, bottom + 1, 24):
                page.draw_line((40, y), (right, y))
            for row_index, row in enumerate(table):
                for column_index, cell in enumerate(row):
                    page.insert_text((45 + 110 * column_index, 55 + 24 * row_index), cell)
        pdf_bytes = pdf.tobytes()

    db.init_db()
    user_id = _user("pdf_direction")
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.pdf", pdf_bytes, "application/pdf")},
                data={"statement_currency": "RSD"},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["format"] == "pdf"
        assert [(r["description"], r["amount"]) for r in body["rows"]] == expenses
        assert body["counts"]["total"] == len(expenses)
        assert body["counts"]["incoming"] == incoming
        assert body["incoming_totals"] == (
            [{"currency": "RSD", "amount": 90000.0}] if incoming else [])
    finally:
        db.delete_user_account(user_id)


def test_parse_rejects_unsupported_type_and_unparseable_file(keyword_only):
    db.init_db()
    user_id = _user("parse_reject")
    try:
        with _client(user_id) as client:
            unsupported = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("sheet.xlsx", b"PK\x03\x04", "application/vnd.ms-excel")})
            empty = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("blank.csv", b"", "text/csv")})
            garbage = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("junk.csv", b"\x00\x01\x02\xff\xfe not a csv", "text/csv")})
        assert unsupported.status_code == 415
        assert unsupported.json()["detail"]["code"] == "IMPORT_UNSUPPORTED_TYPE"
        assert empty.status_code == 400
        assert empty.json()["detail"]["code"] == "IMPORT_FILE_INVALID"
        assert garbage.status_code == 400
        assert garbage.json()["detail"]["code"] == "IMPORT_FILE_INVALID"
    finally:
        db.delete_user_account(user_id)


def test_parse_rejects_oversized_file(monkeypatch):
    db.init_db()
    user_id = _user("parse_too_big")
    # The real 20MB boundary is enforced by the service; exercising it over
    # multipart HTTP is pathologically slow through the TestClient, so the
    # route-level test shrinks the cap and asserts the same 413 envelope.
    monkeypatch.setattr(bic, "MAX_UPLOAD_BYTES", 1024)
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("huge.csv", b"1,2,3\n" * 1024, "text/csv")})
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "IMPORT_TOO_LARGE"
    finally:
        db.delete_user_account(user_id)


def test_service_rejects_real_20mb_boundary_without_parsing():
    import pytest as _pytest

    from services.bank_import_commands import (ImportTooLarge,
                                               preview_bank_import)
    db.init_db()
    user_id = _user("parse_too_big_service")
    try:
        payload = b"Started Date,Description,Amount,Currency\n" + \
                  b"2026-01-15,x,-1,EUR\n" * 1_100_000
        assert len(payload) > 20 * 1024 * 1024
        with _pytest.raises(ImportTooLarge):
            preview_bank_import(user_id, "huge.csv", payload)
    finally:
        db.delete_user_account(user_id)


def test_parse_counts_the_rows_that_could_not_be_read(keyword_only):
    user_id = _user("unreadable")
    try:
        response = _client(user_id).post(
            "/api/web/v1/activity/import/parse",
            files={"file": ("statement.csv", (
                "Date;Description;Amount\n2026-12-01;A;1 234,56\n2026-12-02;B;2,00\n"
                "2026-12-03;C;€3,00\n2026-12-04;D;\n").encode(), "text/csv")})
        assert response.status_code == 200, response.text
        body = response.json()
        assert [row["amount"] for row in body["rows"]] == [1234.56, 2.0]
        assert body["counts"] == {"total": 2, "importable": 2, "duplicate": 0,
                                  "invalid": 0, "unreadable": 1, "incoming": 0,
                                  "above_amount_limit": 0}
    finally:
        db.delete_user_account(user_id)


def test_parse_drops_nonfinite_amount_rows_instead_of_500(keyword_only):
    """REQUIRED regression: "inf"/"1e400" amount cells must behave like NaN
    (dropped at parse) — never reach the response model as inf (500)."""
    db.init_db()
    user_id = _user("parse_nonfinite")
    revision_before = db.get_data_revision(user_id)
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("nonfinite.csv", NONFINITE_AMOUNT_CSV.encode(),
                                "text/csv")})
        assert response.status_code == 200
        body = response.json()
        assert body["counts"]["total"] == 1
        assert [r["description"] for r in body["rows"]] == ["LIDL Shop"]
        assert db.get_data_revision(user_id) == revision_before
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_parse_excludes_integer_date_cells_instead_of_500(keyword_only):
    """REQUIRED regression: integer/Excel-serial date cells must be excluded
    like unparseable dates — mixed with a valid ISO row the file still parses
    (200, serial row dropped); an all-serial file is 400, never a 500."""
    db.init_db()
    user_id = _user("parse_int_dates")
    try:
        with _client(user_id) as client:
            mixed = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("serial_mixed.csv", SERIAL_DATE_MIXED_CSV.encode(),
                                "text/csv")})
            serial_only = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("serial_only.csv", SERIAL_DATE_ONLY_CSV.encode(),
                                "text/csv")})
        assert mixed.status_code == 200
        body = mixed.json()
        assert [r["description"] for r in body["rows"]] == ["KFC LUNCH"]
        assert body["counts"]["total"] == 1
        assert serial_only.status_code == 400
        assert serial_only.json()["detail"]["code"] == "IMPORT_FILE_INVALID"
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── POST /activity/import/apply ───────────────────────────────────────────────

def _apply_payload(rows):
    return {"rows": rows}


def _row(**overrides):
    base = {
        "date": "2026-01-15", "description": "LIDL Shop",
        "amount": 23.5, "currency": "EUR",
        "category": "Groceries", "subcategory": "Groceries",
    }
    base.update(overrides)
    return base


def test_apply_happy_path_writes_rows_revision_audit_and_telemetry(keyword_only):
    db.init_db()
    user_id = _user("apply_happy")
    db.save_settings(user_id, {"currency_rates": {"USD": 1.08}})
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "apply-happy-1"},
                json=_apply_payload([
                    _row(),
                    _row(date="2026-01-16", description="US STORE", amount=10.8,
                         currency="USD", category="Shopping",
                         subcategory="Clothing & Accessories"),
                ]))
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert "undo_token" not in body  # legacy import has no undo
        assert body["summary"] == {"imported": 2, "skipped_duplicate": 0,
                                   "skipped_invalid": 0, "failed": 0}
        assert len(body["affected_ids"]) == 2
        assert body["revision"] == db.get_data_revision(user_id)

        expenses = db.get_expenses(user_id)
        assert len(expenses) == 2
        by_desc = expenses.set_index("description")
        lidl = by_desc.loc["LIDL Shop"]
        usd = by_desc.loc["US STORE"]
        # amount_eur recomputed server-side from the user's rates.
        assert usd["amount_eur"] == pytest.approx(10.0)
        assert usd["currency"] == "USD"
        assert lidl["notes"] == "Imported from bank statement"
        # Suggest telemetry: keyword suggestion accepted for both rows.
        assert lidl["suggest_source"] == "keywords"
        assert lidl["suggest_category"] == "Groceries"
        assert bool(lidl["suggest_accepted"]) is True
        assert lidl["suggest_model_version"] is None
        assert lidl["suggest_merchant"] == "lidl"  # normalized merchant

        from db import AuditLog, get_session
        with get_session() as s:
            audits = s.query(AuditLog).filter(
                AuditLog.user_id == user_id, AuditLog.action == "CREATE",
                AuditLog.table_name == "expenses").count()
        assert audits == 2
    finally:
        db.delete_user_account(user_id)


def test_apply_rejects_wrong_category_telemetry_and_converted_rows(keyword_only):
    db.init_db()
    user_id = _user("apply_corrected")
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "apply-corrected-1"},
                json=_apply_payload([_row(category="Transport",
                                          subcategory="Fuel")]))
        assert response.status_code == 200
        expenses = db.get_expenses(user_id)
        assert len(expenses) == 1
        row = expenses.iloc[0]
        # The user's final category wins and is recorded as a correction.
        assert row["category"] == "Transport"
        assert bool(row["suggest_accepted"]) is False
    finally:
        db.delete_user_account(user_id)


def test_apply_skips_duplicates_invalid_and_continues(keyword_only):
    db.init_db()
    user_id = _user("apply_skips")
    db.add_expense(user_id, {
        "date": date(2026, 1, 15), "category": "Groceries",
        "subcategory": "Groceries", "description": "lidl shop",
        "amount": 23.5, "currency": "EUR", "amount_eur": 23.5,
        "notes": "seeded",
    })
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "apply-skips-1"},
                json=_apply_payload([
                    _row(),                                            # dup vs existing
                    _row(description=""),                              # invalid
                    _row(description="NEG ROW", amount=-5.0),          # invalid
                    _row(description="WEIRD", amount=12.0,
                         currency="XYZ"),                              # invalid (no rate)
                    _row(date="2026-01-17", description="KFC LUNCH",
                         amount=31.0),                                 # imports
                ]))
        assert response.status_code == 200
        body = response.json()
        assert body["summary"]["imported"] == 1
        assert body["summary"]["skipped_duplicate"] == 1
        assert body["summary"]["skipped_invalid"] == 3
        assert body["summary"]["failed"] == 0
        assert body["changed"] is True
        expenses = db.get_expenses(user_id)
        assert len(expenses) == 2  # seeded + KFC only
        assert set(expenses["description"]) == {"lidl shop", "KFC LUNCH"}
    finally:
        db.delete_user_account(user_id)


def test_apply_counts_the_duplicates_that_were_left_out(keyword_only):
    db.init_db()
    user_id = _user("apply_left_out")
    file_row = {"date": "2026-01-15", "description": "LIDL Shop",
                "amount": 23.5, "currency": "EUR"}
    try:
        with _client(user_id) as client:
            def apply(key, **extra):
                response = client.post(
                    "/api/web/v1/activity/import/apply",
                    headers={"Idempotency-Key": key},
                    json={"rows": [_row()], **extra})
                assert response.status_code == 200
                return response.json()["summary"]

            assert apply("left-out-1")["imported"] == 1
            assert apply("left-out-2")["skipped_duplicate"] == 1
            second = apply("left-out-3", skipped_duplicates=[file_row])
            assert second["imported"] == 1
            assert apply("left-out-3", skipped_duplicates=[file_row]) == second
            assert apply("left-out-4", skipped_duplicates=[file_row])["imported"] == 0
        assert len(db.get_expenses(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


def test_apply_idempotency_replay_and_key_reuse(keyword_only):
    db.init_db()
    user_id = _user("apply_idem")
    try:
        with _client(user_id) as client:
            headers = {"Idempotency-Key": "import-once"}
            first = client.post(
                "/api/web/v1/activity/import/apply", headers=headers,
                json=_apply_payload([_row()]))
            retry = client.post(
                "/api/web/v1/activity/import/apply", headers=headers,
                json=_apply_payload([_row()]))
            mismatch = client.post(
                "/api/web/v1/activity/import/apply", headers=headers,
                json=_apply_payload([_row(description="OTHER SHOP")]))
            missing = client.post(
                "/api/web/v1/activity/import/apply",
                json=_apply_payload([_row()]))
        assert first.status_code == retry.status_code == 200
        assert retry.json() == first.json()
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert missing.status_code == 400
        assert missing.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
        assert len(db.get_expenses(user_id)) == 1  # replay did not double-import
    finally:
        db.delete_user_account(user_id)


def test_apply_enforces_csrf():
    db.init_db()
    user_id = _user("apply_csrf")
    try:
        with _client(user_id, csrf_enforced=True) as client:
            forbidden = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "csrf-missing"},
                json=_apply_payload([_row()]))
            allowed = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "csrf-ok", "X-CSRF-Token": "token-ok"},
                json=_apply_payload([_row()]))
        assert forbidden.status_code == 403
        assert forbidden.json()["detail"]["code"] == "CSRF_INVALID"
        assert allowed.status_code == 200
    finally:
        db.delete_user_account(user_id)


def test_parse_enforces_csrf(keyword_only):
    db.init_db()
    user_id = _user("parse_csrf")
    try:
        with _client(user_id, csrf_enforced=True) as client:
            forbidden = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.csv", REVOLUT_CSV.encode(), "text/csv")})
            allowed = client.post(
                "/api/web/v1/activity/import/parse",
                headers={"X-CSRF-Token": "token-ok"},
                files={"file": ("statement.csv", REVOLUT_CSV.encode(), "text/csv")})
        assert forbidden.status_code == 403
        assert forbidden.json()["detail"]["code"] == "CSRF_INVALID"
        assert allowed.status_code == 200
    finally:
        db.delete_user_account(user_id)


def test_http_apply_rejects_nonfinite_amount_rows(keyword_only):
    """allow_inf_nan=False pins the boundary: NaN/inf amounts in the JSON body
    must be rejected with 422 before the service runs — nothing written.
    (Raw bodies: httpx's json= encoder refuses NaN/Infinity client-side.)"""
    db.init_db()
    user_id = _user("apply_http_nonfinite")

    def _body(amount_literal: str) -> str:
        row = _row(description="NONFINITE ROW")
        row["amount"] = amount_literal  # raw JSON literal placeholder
        import json as _json
        text = _json.dumps(_apply_payload([row]))
        return text.replace('"' + amount_literal + '"', amount_literal)

    try:
        with _client(user_id) as client:
            nan_response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "nan-1",
                         "Content-Type": "application/json"},
                content=_body("NaN"))
            inf_response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "inf-1",
                         "Content-Type": "application/json"},
                content=_body("Infinity"))
        assert nan_response.status_code == 422
        assert inf_response.status_code == 422
        assert nan_response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert inf_response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert db.get_expenses(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_service_apply_counts_nonfinite_rows_invalid_and_continues(keyword_only):
    """Service-level guard, independent of pydantic: NaN/inf rows are counted
    in skipped_invalid while the valid rows are still written."""
    db.init_db()
    user_id = _user("apply_svc_nonfinite")
    try:
        result = bic.apply_bank_import(
            user_id,
            [
                _row(description="NAN ROW", amount=float("nan")),
                _row(),
                _row(description="INF ROW", amount=float("inf")),
            ],
            idempotency_key=None,
        )
        assert result["summary"]["imported"] == 1
        assert result["summary"]["skipped_invalid"] == 2
        assert result["changed"] is True
        expenses = db.get_expenses(user_id)
        assert list(expenses["description"]) == ["LIDL Shop"]
    finally:
        db.delete_user_account(user_id)


def test_apply_row_write_failure_does_not_lose_the_batch(keyword_only, monkeypatch):
    """SAVEPOINT independence: one row whose DB write raises is counted in
    `failed`, the rest of the batch persists, and the revision bumps exactly
    once for the whole import."""
    db.init_db()
    user_id = _user("apply_failed_row")
    real_add = db._add_expense_in_session

    def flaky_add(session, uid, row, *args, **kwargs):
        if str(row.get("description")) == "BOOM ROW":
            raise RuntimeError("simulated write failure")
        return real_add(session, uid, row, *args, **kwargs)

    monkeypatch.setattr(db, "_add_expense_in_session", flaky_add)
    try:
        revision_before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "failed-row-1"},
                json=_apply_payload([
                    _row(),
                    _row(date="2026-01-16", description="BOOM ROW", amount=7.0),
                    _row(date="2026-01-17", description="KFC LUNCH", amount=31.0),
                ]))
        assert response.status_code == 200
        body = response.json()
        assert body["summary"] == {"imported": 2, "skipped_duplicate": 0,
                                   "skipped_invalid": 0, "failed": 1}
        assert body["changed"] is True
        # ONE revision bump for the batch, not per row.
        assert body["revision"] == revision_before + 1
        assert body["revision"] == db.get_data_revision(user_id)
        expenses = db.get_expenses(user_id)
        assert set(expenses["description"]) == {"LIDL Shop", "KFC LUNCH"}
    finally:
        db.delete_user_account(user_id)


def test_apply_replay_returns_original_revision_after_interleaved_mutation(
        keyword_only):
    """An exact retry replays the STORED response — an unrelated expense added
    between the original apply and the replay must not change the replayed
    revision."""
    db.init_db()
    user_id = _user("apply_interleaved")
    try:
        with _client(user_id) as client:
            first = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "interleave-1"},
                json=_apply_payload([_row()]))
        original_revision = first.json()["revision"]

        # Unrelated mutation AFTER the import, BEFORE the retry.
        db.add_expense(user_id, {
            "date": date(2026, 2, 1), "category": "Other",
            "subcategory": "Miscellaneous", "description": "unrelated",
            "amount": 1.0, "currency": "EUR", "amount_eur": 1.0,
            "notes": "interleaved",
        })
        db.bump_data_revision(user_id)
        assert db.get_data_revision(user_id) > original_revision

        with _client(user_id) as client:
            replay = client.post(
                "/api/web/v1/activity/import/apply",
                headers={"Idempotency-Key": "interleave-1"},
                json=_apply_payload([_row()]))
        assert replay.status_code == 200
        assert replay.json() == first.json()
        assert replay.json()["revision"] == original_revision
        assert replay.json()["revision"] != db.get_data_revision(user_id)
        # No double import: imported row + the unrelated one only.
        assert len(db.get_expenses(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


# ── GET /activity/categorization/suggest ──────────────────────────────────────

def test_suggest_endpoint_keyword_path(keyword_only):
    db.init_db()
    user_id = _user("suggest_kw")
    try:
        with _client(user_id) as client:
            response = client.get(
                "/api/web/v1/activity/categorization/suggest",
                params={"description": "LIDL 1234 BERLIN"})
        assert response.status_code == 200
        body = response.json()
        assert body["category"] == "Groceries"
        assert body["subcategory"] == "Groceries"
        assert body["source"] == "keywords"
        assert body["confidence"] is None
        assert body["model_version"] is None
    finally:
        db.delete_user_account(user_id)


def test_suggest_endpoint_classifier_path(monkeypatch):
    db.init_db()
    user_id = _user("suggest_clf")
    monkeypatch.setattr(
        forecasting, "suggest_category_and_subcategory",
        _classifier_stub("Transport", "Taxi / Uber", 0.87, 0.61))
    try:
        with _client(user_id) as client:
            response = client.get(
                "/api/web/v1/activity/categorization/suggest",
                params={"description": "some unknown ride"})
        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "classifier"
        assert body["category"] == "Transport"
        assert body["subcategory"] == "Taxi / Uber"
        assert body["confidence"] == pytest.approx(0.87)
        assert body["subcategory_source"] == "classifier"
        assert body["subcategory_confidence"] == pytest.approx(0.61)
        assert body["model_version"] == forecasting.CATEGORIZER_MODEL_VERSION
    finally:
        db.delete_user_account(user_id)


def test_suggest_endpoint_validates_description():
    db.init_db()
    user_id = _user("suggest_valid")
    try:
        with _client(user_id) as client:
            empty = client.get(
                "/api/web/v1/activity/categorization/suggest",
                params={"description": ""})
            missing = client.get("/api/web/v1/activity/categorization/suggest")
        assert empty.status_code == 422
        assert missing.status_code == 422
    finally:
        db.delete_user_account(user_id)


def test_suggest_endpoint_whitespace_description_gets_service_400():
    """A whitespace description passes the route's min_length=1 query
    validation; the service rejects it with the typed 400 envelope."""
    db.init_db()
    user_id = _user("suggest_ws")
    try:
        with _client(user_id) as client:
            response = client.get(
                "/api/web/v1/activity/categorization/suggest",
                params={"description": "   "})
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "SUGGEST_DESCRIPTION_REQUIRED"
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize("at_limit", [False, True])
def test_parse_pdf_reports_rows_above_native_amount_limit(keyword_only, at_limit):
    user_id = _user("pdf_amount_limit")
    try:
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((36, 50), "01.12.2026 FLAT -1.234.567,89")
            if at_limit:
                page.insert_text((36, 70), "02.12.2026 REPAIR -1.000.000,00")
            content = document.tobytes()

        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                data={"statement_currency": "RSD"},
                files={"file": ("statement.pdf", content, "application/pdf")},
            )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["statement_currency"] == "RSD"
        assert body["counts"] == {
            "total": int(at_limit), "importable": int(at_limit), "duplicate": 0,
            "invalid": 0, "unreadable": 0, "incoming": 0, "above_amount_limit": 1,
        }
        assert [row["amount"] for row in body["rows"]] == ([1_000_000] if at_limit else [])
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize(("merchants", "memo"), [
    (["FLAT"], False),
    (["- FLAT"], False),
    (["FLAT"], True),
    (["FLAT", "FLAT"], False),
])
def test_oversized_only_table_does_not_hide_expenses_in_pdf_text(
        keyword_only, merchants, memo):
    user_id = _user("pdf_oversized_table")
    try:
        with pymupdf.open() as document:
            page = document.new_page()
            bottom = 64 + 24 * len(merchants)
            for x in (40, 145, 255, 365):
                page.draw_line((x, 40), (x, bottom))
            for y in range(40, bottom + 1, 24):
                page.draw_line((40, y), (365, y))
            for x, header in zip((45, 150, 260), ("Date", "Description", "Amount")):
                page.insert_text((x, 55), header)
            for index, merchant in enumerate(merchants):
                for x, value in zip((45, 150, 260), ("01.12.2026", merchant, "-1.234.567,89")):
                    page.insert_text((x, 79 + 24 * index), value)
            if memo:
                page.insert_text((40, bottom + 16), "Memo line")
            page.insert_text((40, bottom + 32), "02.12.2026 SHOP -20,00")
            page.insert_text((40, bottom + 59), "03.12.2026 MARKET -30,00")
            content = document.tobytes()

        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.pdf", content, "application/pdf")},
            )

        assert response.status_code == 200, response.text
        body = response.json()
        assert [(row["description"], row["amount"]) for row in body["rows"]] == [
            ("SHOP", 20.0), ("MARKET", 30.0),
        ]
        assert body["counts"]["above_amount_limit"] == len(merchants)
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize("debit_header", [False, True])
def test_oversized_pdf_debit_still_distinguishes_an_incoming_payment(keyword_only, debit_header):
    user_id = _user("pdf_oversized_debit")
    try:
        with pymupdf.open() as document:
            page = document.new_page()
            if debit_header:
                for x in (40, 145, 255, 365):
                    page.draw_line((x, 40), (x, 88))
                for y in (40, 64, 88):
                    page.draw_line((40, y), (365, y))
                for x, header, value in zip(
                        (45, 150, 260), ("Date", "Description", "Debit"),
                        ("01.12.2026", "FLAT", "1.234.567,89")):
                    page.insert_text((x, 55), header)
                    page.insert_text((x, 79), value)
            else:
                page.insert_text((36, 50), "01.12.2026 FLAT -1.234.567,89")
            page.insert_text((40, 120), "02.12.2026 SALARY +30,00")
            content = document.tobytes()

        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.pdf", content, "application/pdf")},
            )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["rows"] == []
        assert body["counts"]["above_amount_limit"] == 1
        assert body["counts"]["incoming"] == 1
        assert body["incoming_totals"] == [{"currency": "EUR", "amount": 30.0}]
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize("fallback_layout", ["text", "borderless"])
def test_oversized_pdf_table_fallback_preserves_credit_columns(
        keyword_only, monkeypatch, fallback_layout):
    import pdf_import

    oversized = ["01.12.2026", "BONUS", "1.234.567,89"]

    class FakePage:
        def extract_tables(self, settings):
            if settings["vertical_strategy"] == "lines":
                header = "Credit" if fallback_layout == "text" else "Amount"
                return [[["Date", "Description", header], oversized]]
            if fallback_layout == "borderless":
                return [[["Date", "Description", "Credit"], oversized,
                         ["02.12.2026", "SALARY", "30,00"]]]
            return []

        def extract_text(self):
            return "01.12.2026 BONUS +1.234.567,89\n02.12.2026 SHOP +20,00"

    class FakePDF:
        pages = [FakePage()]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(pdf_import.pdfplumber, "open", lambda _: FakePDF())
    parsed = pdf_import.extract_transactions_from_pdf(b"fake")
    if fallback_layout == "text":
        assert parsed["amount"].tolist() == pytest.approx([1234567.89, 20.0])
        assert parsed.attrs["credit_rows"] == (0,)
        expected_expenses, expected_incoming = [("SHOP", 20.0)], []
    else:
        assert parsed["amount"].tolist() == pytest.approx([1234567.89, 30.0])
        assert parsed.attrs["credit_rows"] == (0, 1)
        expected_expenses = []
        expected_incoming = [{"currency": "EUR", "amount": 30.0}]

    user_id = _user("pdf_oversize_credit_fallback")
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                files={"file": ("statement.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"]["above_amount_limit"] == 1
        assert body["counts"]["incoming"] == len(expected_incoming)
        assert [(row["description"], row["amount"]) for row in body["rows"]] == expected_expenses
        assert body["incoming_totals"] == expected_incoming
    finally:
        db.delete_user_account(user_id)


@pytest.mark.parametrize("large_row", [
    ("01.12.2026 FLAT 10,00 EUR -1.234.567,89 97.649,60",),
    ("01.12.2026 FLAT 0183", "10,00 EUR -1.234.567,89 97.649,60"),
], ids=["inline", "wrapped"])
def test_pdf_preview_counts_oversized_local_amount_after_foreign_amount(
        keyword_only, large_row):
    user_id = _user("pdf_large_local_amount")
    try:
        with pymupdf.open() as document:
            page = document.new_page()
            for index, line in enumerate((*large_row, "02.12.2026 SHOP -20,00")):
                page.insert_text((36, 50 + 20 * index), line)
            content = document.tobytes()

        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/activity/import/parse",
                data={"statement_currency": "RSD"},
                files={"file": ("statement.pdf", content, "application/pdf")},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"]["above_amount_limit"] == 1
        assert body["counts"]["incoming"] == 0
        assert [(row["description"], row["amount"]) for row in body["rows"]] == [("SHOP", 20.0)]
    finally:
        db.delete_user_account(user_id)
