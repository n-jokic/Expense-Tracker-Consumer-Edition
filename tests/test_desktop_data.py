"""NJO-14 — export, backups and the inbox in the desktop Settings page."""

import io
import json
import os
import threading
import zipfile
from datetime import datetime, timedelta, timezone

import openpyxl
import pytest

import db
import github_backup
import notifications
import rates
from crypto import decrypt_str
from desktop_client import API, code, signed_in
from services import daily_jobs, day_rates

GITHUB = {"enabled": True, "repo": "me/backup", "retention_days": 7}
INBOX = {"host": "imap.example.test", "user": "me@example.test"}
EMAIL = {"enabled": True, "alert_email": "me@example.test",
         "host": "smtp.example.test", "port": 587, "user": "me",
         "reminder_days": 0, "weekly_summary": True}


def save(desktop, form, body, **kwargs):
    rev = desktop.get("/data")[form]["revision"]
    return desktop.post(f"/data/{form}", body, **{"rev": rev, **kwargs})


def rows(content):
    return list(openpyxl.load_workbook(io.BytesIO(content)).active.values)


# ── Export ────────────────────────────────────────────────────────────────────

def test_export_holds_the_data_but_no_credentials(desktop):
    desktop.expense(description="=1+1")
    save(desktop, "github", {**GITHUB, "token": "gh-secret"})
    save(desktop, "inbox", {**INBOX, "password": "mail-secret"})
    db.save_settings(desktop.user_id, {"smtp_user": "smtp-account",
                                       "alert_email": "alert@example.test",
                                       "ai_api_key_enc": "ai-ciphertext"})
    listed = {t["name"]: t["rows"] for t in desktop.get("/data")["exports"]}
    assert listed["expenses"] == 1 and "loans" not in listed  # no empty tables

    response = desktop.client.get(f"{API}/data/export.zip")
    assert "expense_tracker_export.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert {n.removesuffix(".xlsx") for n in archive.namelist()} == set(listed)
        header, values = rows(archive.read("settings.xlsx"))
        settings = dict(zip(header, values))
    assert settings["gh_repo"] == "me/backup"
    assert not [n for n in settings if n.endswith("_enc")
                or n.startswith(("smtp", "imap")) or n == "alert_email"]

    one = desktop.client.get(f"{API}/data/exports/expenses")
    header, row = rows(one.content)
    assert dict(zip(header, row))["description"].lstrip("'") == "=1+1"
    cell = openpyxl.load_workbook(io.BytesIO(one.content)).active.cell(
        2, header.index("description") + 1)
    assert cell.data_type == "s"  # text, not a formula


def test_export_is_only_for_the_owner(desktop):
    desktop.expense(description="Private")
    with signed_in("desktop_data_other") as other:
        names = [t["name"] for t in other.get("/data")["exports"]]
        assert "expenses" not in names
        assert code(other.client.get(f"{API}/data/exports/expenses")) == (
            404, "EXPORT_NOT_FOUND")
    desktop.client.cookies.clear()
    assert desktop.client.get(f"{API}/data/export.zip").status_code == 401


# ── Connections ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("form, body, secret, column", [
    ("github", GITHUB, "token", "gh_token_enc"),
    ("inbox", INBOX, "password", "imap_app_password_enc"),
    ("email", EMAIL, "password", "smtp_password_enc"),
])
def test_a_secret_is_stored_encrypted_and_never_returned(desktop, form, body, secret, column):
    first = save(desktop, form, {**body, secret: "s3cret-value"}, key="k1")
    assert first.status_code == 200, first.text
    view = desktop.get("/data")
    assert view[form][f"{secret}_set"] is True
    assert "s3cret-value" not in json.dumps(view)
    stored = db.get_settings(desktop.user_id)[column]
    assert decrypt_str(stored) == "s3cret-value" and stored not in json.dumps(view)

    assert save(desktop, form, {**body, secret: "s3cret-value"}, key="k1").json() == first.json()
    assert code(save(desktop, form, {**body, secret: "other"}, key="k1")) == (
        409, "IDEMPOTENCY_KEY_REUSED")
    assert save(desktop, form, body).status_code == 200  # blank keeps it
    assert decrypt_str(db.get_settings(desktop.user_id)[column]) == "s3cret-value"
    with db.get_session() as session:
        traces = [str((r.request_hash, r.response_json)) for r in session.query(
            db.MutationIdempotency).filter_by(actor_id=desktop.user_id)]
        traces += [str(r.details) for r in session.query(db.AuditLog)
                   .filter_by(user_id=desktop.user_id)]
    assert traces and "s3cret-value" not in "".join(traces)


def test_a_stale_form_changes_nothing(desktop):
    old = desktop.get("/data")["github"]["revision"]
    assert code(desktop.post("/data/github", GITHUB)) == (428, "SETTINGS_REVISION_REQUIRED")
    assert save(desktop, "inbox", INBOX).status_code == 200  # another form
    assert desktop.post("/data/github", GITHUB, rev=old).status_code == 200
    assert code(desktop.post("/data/github", {**GITHUB, "repo": "me/other"}, rev=old)) == (
        409, "SETTINGS_REVISION_CONFLICT")
    assert desktop.get("/data")["github"]["repo"] == "me/backup"


@pytest.mark.parametrize("repo", ["", "backup", "me/", "a/b/c"])
def test_an_enabled_backup_needs_a_repository(desktop, repo):
    assert code(save(desktop, "github", {**GITHUB, "repo": repo})) == (
        422, "MUTATION_REJECTED")


@pytest.mark.parametrize("form, body", [("inbox", INBOX), ("email", EMAIL)])
def test_a_stored_password_is_not_sent_to_a_new_server(desktop, form, body):
    save(desktop, form, {**body, "password": "s3cret"})
    moved = {**body, "host": "mail.other.test"}
    assert code(save(desktop, form, moved)) == (422, "MUTATION_REJECTED")
    assert desktop.get("/data")[form]["host"] == body["host"]
    assert save(desktop, form, {**moved, "password": "new"}).status_code == 200


def test_enabled_email_alerts_need_an_address(desktop):
    assert code(save(desktop, "email", {**EMAIL, "alert_email": " "})) == (
        422, "MUTATION_REJECTED")
    off = {**EMAIL, "enabled": False, "alert_email": ""}
    assert save(desktop, "email", off).status_code == 200


def test_the_test_email_uses_the_saved_settings_once_per_key(desktop, monkeypatch):
    sent = []
    answers = iter([(False, "Connection refused"), (True, "OK")])
    monkeypatch.setattr(notifications, "send_email",
                        lambda *args: (sent.append(args[:5]), next(answers))[1])
    assert code(desktop.post("/data/email/test")) == (422, "MUTATION_REJECTED")
    save(desktop, "email", {**EMAIL, "password": "s3cret"})
    failed = desktop.post("/data/email/test", key="k1")
    assert code(failed) == (502, "EMAIL_FAILED") and "refused" in failed.text
    for _ in range(2):  # the second call is a replay
        assert desktop.post("/data/email/test", key="k1").json()["message"] == (
            "Test email sent to me@example.test.")
    assert sent == [("smtp.example.test", 587, "me", "s3cret", "me@example.test")] * 2


# ── Backups ───────────────────────────────────────────────────────────────────

def test_backup_now_makes_one_file_per_key(desktop):
    before = set(os.listdir(db.BACKUP_DIR)) if os.path.isdir(db.BACKUP_DIR) else set()
    first = desktop.post("/data/backup", key="k1")
    assert first.status_code == 200, first.text
    assert desktop.post("/data/backup", key="k1").json() == first.json()
    new = {n for n in set(os.listdir(db.BACKUP_DIR)) - before if n.endswith(".db")}
    assert len(new) == 1 and new.pop() in first.json()["message"]
    assert desktop.get("/data")["last_backup"]


def test_a_failed_backup_is_shown_until_the_next_good_one(desktop, monkeypatch, tmp_path):
    (tmp_path / "file").touch()
    with monkeypatch.context() as broken:
        broken.setattr(db, "BACKUP_DIR", str(tmp_path / "file"))
        with pytest.raises(OSError):
            db.backup_db(force=True)
    assert str(tmp_path / "file") in desktop.get("/data")["last_backup_error"]
    desktop.post("/data/backup", key="after")
    assert desktop.get("/data")["last_backup_error"] is None


def test_github_backup_starts_once_per_key(desktop, monkeypatch):
    assert code(desktop.post("/data/github/run")) == (422, "MUTATION_REJECTED")
    save(desktop, "github", {**GITHUB, "token": "gh-secret"})
    runs, done = [], threading.Event()
    monkeypatch.setattr(github_backup, "run_github_backup",
                        lambda user_id: (runs.append(user_id), done.set()))
    for _ in range(2):
        assert desktop.post("/data/github/run", key="k1").json()["message"] == "Backup started."
    assert done.wait(5)
    with github_backup._lock:
        assert desktop.get("/data")["github"]["running"] is True
        busy = desktop.post("/data/github/run", key="k2").json()
    assert busy["message"] == "A backup is already running."
    assert runs == [desktop.user_id]


def test_daily_jobs_back_up_without_a_signed_in_user(desktop, monkeypatch):
    calls = []
    monkeypatch.setattr(db, "backup_db", lambda: calls.append("local"))
    monkeypatch.setattr(github_backup, "maybe_auto_backup",
                        lambda user_id, settings: calls.append(
                            (user_id, settings["gh_repo"])))
    monkeypatch.setattr(rates, "fetch_live_rates", lambda: None)
    monkeypatch.setattr(day_rates, "update_history", lambda: None)
    save(desktop, "github", GITHUB)
    daily_jobs.run_due_jobs()
    assert calls[0] == "local" and (desktop.user_id, "me/backup") in calls


def test_daily_jobs_refresh_old_exchange_rates(desktop, monkeypatch):
    fetched = []
    monkeypatch.setattr(db, "backup_db", lambda: None)
    monkeypatch.setattr(day_rates, "update_history", lambda: None)
    monkeypatch.setattr(rates, "fetch_live_rates",
                        lambda: fetched.append(1) or {"EUR": 1.0, "RSD": 118.5})

    def stored(updated_at):
        fetched.clear()
        db.save_settings(desktop.user_id, {
            "currency_rates": {"RSD": 100.0, "USD": 1.5}, "rates_updated_at": updated_at})
        daily_jobs.run_due_jobs()
        return db.get_settings(desktop.user_id)["currency_rates"]

    now = datetime.now(timezone.utc)
    assert stored(now - timedelta(days=2)) == {"RSD": 100.0, "USD": 1.5}
    old = now - timedelta(days=rates.RATES_MAX_AGE_DAYS)
    assert stored(old) == {"EUR": 1.0, "RSD": 118.5, "USD": 1.5}
    assert not rates.rates_are_stale(db.get_settings(desktop.user_id))
    # Offline: the last known rates stay, and the next check tries again.
    monkeypatch.setattr(rates, "fetch_live_rates", lambda: None)
    assert stored(old) == {"RSD": 100.0, "USD": 1.5}
    assert rates.rates_are_stale(db.get_settings(desktop.user_id))


@pytest.mark.parametrize("path, body", [
    ("/data/backup", None), ("/data/github/run", None),
    ("/data/github", GITHUB), ("/data/inbox", INBOX),
    ("/data/email", EMAIL), ("/data/email/test", None),
])
def test_writes_need_the_csrf_token(desktop, path, body):
    desktop.csrf = "wrong"
    assert code(desktop.post(path, body, rev="x")) == (403, "CSRF_INVALID")
