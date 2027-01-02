"""Malformed or hostile input gets a clear answer and breaks nothing later."""

import email
import io
import json
import time
import zipfile
from datetime import date

import openpyxl
import pytest
import requests
from fastapi.testclient import TestClient

import api
import db
import github_backup
from crypto import encrypt_str
from desktop_client import code
from ingestion.receipt.line_item_extractor import extract_line_items
from services import mail_poller
from services.mail_ingestion import parse_email_text


@pytest.mark.parametrize("text", [
    "a" + " " * 60_000 + "b",
    "Milk 2,00" + "\t" * 60_000 + "x",
    "a" + "." * 60_000 + "b 2,00",
    "1,00 " * 20_000,
    "123 " * 25_000,
])
def test_a_long_line_is_parsed_quickly(text):
    parse_email_text("Milk 2,00")  # loads the parser
    start = time.process_time()
    parse_email_text(text)
    assert time.process_time() - start < 5  # was minutes


def test_html_with_many_open_brackets_is_stripped_quickly():
    message = email.message_from_string(
        "Content-Type: multipart/mixed; boundary=b\n\n--b\n"
        "Content-Type: text/html\n\n<p>Milk 2,00</p>" + "<" * 200_000 + "\n--b--\n")
    start = time.process_time()
    text = mail_poller._extract_text(message)
    assert time.process_time() - start < 5
    assert "Milk 2,00" in text and "<p>" not in text


def test_gaps_and_trailing_marks_do_not_change_a_product_row():
    assert extract_line_items("Desk \t  lamp ...  2 x   12,45    24,90") == [
        {"description": "Desk lamp", "quantity": 2, "unit_price": 12.45,
         "line_total": 24.90}]


class _Inbox:
    """An inbox with one deeply nested email and one normal email."""
    nested = "".join(f"Content-Type: multipart/mixed; boundary=b{i}\n\n--b{i}\n"
                     for i in range(3000)).encode()
    mails = {b"1": nested, b"2": b"Subject: Order\n\nMilk 2,00\n"}

    def __init__(self, *_args, **_kwargs):
        pass

    def login(self, *_args):
        pass

    def select(self, *_args, **_kwargs):
        pass

    def logout(self):
        pass

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [b"1 2"]
        return "OK", [(b"", self.mails[args[0]])]


def test_an_email_nested_too_deep_does_not_block_the_inbox(desktop, monkeypatch):
    monkeypatch.setattr(mail_poller.imaplib, "IMAP4_SSL", _Inbox)
    db.save_settings(desktop.user_id, {
        "imap_host": "mail.test", "imap_user": "me",
        "imap_app_password_enc": encrypt_str("pw")})
    result = mail_poller.fetch_candidates(desktop.user_id)
    assert result["uids_without_candidates"] == ["1"]
    assert [c["uid"] for c in result["candidates"]] == ["2"]


def test_a_changed_ai_server_needs_a_new_key(desktop):
    def save(**fields):
        revision = desktop.get("/settings/ai")["revision"]
        return desktop.send("PATCH", "/settings/ai", fields, rev=revision)

    assert save(ai_provider="api", ai_api_kind="openai_compatible",
                ai_api_key="sk-one").status_code == 200
    default = "https://openrouter.ai/api/v1"
    assert save(ai_api_base=default).status_code == 200  # was the blank default
    for base in ("https://other.test/v1", "http://openrouter.ai/api/v1",
                 "https://[bad"):
        assert code(save(ai_api_base=base)) == (422, "MUTATION_REJECTED")
    assert db.get_settings(desktop.user_id)["ai_api_base"] == default
    assert save(ai_api_base="https://other.test/v1",
                ai_api_key="sk-two").status_code == 200


def test_an_ai_key_that_cannot_be_stored_is_rejected(desktop):
    revision = desktop.get("/settings/ai")["revision"]
    response = desktop.client.request(
        "PATCH", "/api/web/v1/settings/ai", content='{"ai_api_key": "\\ud800"}',
        headers={"X-CSRF-Token": desktop.csrf, "If-Match": str(revision),
                 "Content-Type": "application/json"})
    assert code(response) == (422, "MUTATION_REJECTED")


def test_a_failed_backup_does_not_store_the_token(desktop, monkeypatch):
    def send(self, request, **_kwargs):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(requests.Session, "send", send)
    db.save_settings(desktop.user_id, {
        "gh_repo": "a/b", "gh_token_enc": encrypt_str("ghp_first\nsecond")})
    github_backup.run_github_backup(desktop.user_id)
    error = db.get_settings(desktop.user_id)["gh_last_error"]
    assert error and "ghp_first" not in error


def test_control_characters_do_not_break_the_export(desktop):
    desktop.expense(description="Sh\x00op\x01")
    response = desktop.client.get("/api/web/v1/data/export.zip")
    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    sheet = openpyxl.load_workbook(io.BytesIO(archive.read("expenses.xlsx"))).active
    assert "Shop" in [cell.value for cell in sheet[2]]


@pytest.mark.parametrize("path,body", [
    ("/plan/savings/goals", {"goal_name": "New", "initial_deposit": {"amount": 1e308}}),
    ("/plan/savings/deposit", {"goal_name": "Trip", "amount": 1e308}),
    ("/plan/savings/withdraw", {"goal_name": "Trip", "amount": 1e308}),
    ("/plan/savings/terms", {
        "goal_name": "Trip", "name": "T", "amount": 1e308, "annual_rate_pct": 1,
        "start_date": "2026-01-01", "maturity_date": "2027-01-01"}),
])
def test_a_huge_amount_is_rejected(desktop, path, body):
    db.add_income(desktop.user_id, {
        "date": date(2026, 1, 5), "source": "Job", "actual": 1000.0,
        "actual_eur": 1000.0, "currency": "EUR"})
    assert desktop.post("/plan/savings/goals", {
        "goal_name": "Trip", "initial_deposit": {"amount": 100},
        "target_amount": 500}).status_code == 200
    assert code(desktop.post(path, body)) == (422, "MUTATION_REJECTED")


@pytest.mark.parametrize("method,path", [
    ("DELETE", "/plan/budgets/{}"),
    ("POST", "/ml/models/{}/activate"),
    ("POST", "/ml/models/{}/deactivate"),
    ("POST", "/ml/models/{}/discard"),
    ("POST", "/household/members/{}/kick"),
    ("POST", "/sync/conflicts/{}/resolve"),
])
def test_an_id_beyond_the_database_range_is_rejected(desktop, method, path):
    body = {"choice": "device"} if "conflicts" in path else {}
    response = desktop.send(method, path.format(10**24), body, rev="1")
    assert code(response) == (422, "VALIDATION_ERROR")


def _sync(desktop, table, fields, row_id="bad-row"):
    _device, pairing_code = db.create_pairing_device(desktop.user_id)
    token = db.complete_pairing(pairing_code)
    changes = [{"table": table, "id": row_id, "fields": fields}]
    with TestClient(api.app) as phone:
        # json.dumps, as httpx refuses to encode these values
        return phone.post("/api/v2/sync", content=json.dumps({"changes": changes}),
                          headers={"Authorization": f"Bearer {token}",
                                   "Content-Type": "application/json"})


@pytest.mark.parametrize("table,fields", [
    ("savings", {"goal_name": "Trip", "deposited": 5}),  # no date
    ("expenses", {"description": "Shop", "amount": 5}),  # no date
    ("income", {"source": "Job", "actual": 5}),  # no date
    ("loans", {"name": "Car", "start_date": "9999-12-31"}),
    ("loans", {"name": "Car", "term_months": float("inf")}),
    ("recurring", {"description": "Rent", "sort_order": 10**24}),
    ("trips", {"name": "Rome", "dest_currency": "X" * 13}),
    ("expenses", {"description": "\ud800"}),
    ("expenses", {"currency": "\ud800"}),
])
def test_the_phone_sync_reports_a_bad_row(desktop, table, fields):
    response = _sync(desktop, table, fields)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["failed"]] == ["bad-row"]
    for page in ("/home", "/plan", "/plan/loans", "/travel", "/wealth"):
        desktop.get(page)


def test_the_phone_sync_survives_a_bad_id(desktop):
    long = _sync(desktop, "trips", {"name": "Rome"}, row_id="x" * 65)
    assert long.json()["failed"] == [
        {"id": "x" * 65, "table": "trips", "error": "id too long"}]
    assert _sync(desktop, "trips", {"name": "Rome"}, row_id="\ud800").status_code == 200
    assert len(desktop.get("/travel")["trips"]) == 1
