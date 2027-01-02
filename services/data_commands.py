"""services/data_commands.py — data export, backups, the email inbox and email
alerts for the desktop Settings page (legacy Data and Notifications tabs).

Stored credentials are write-only: a read shows only if one is set."""

from __future__ import annotations

import io
import json
import os
import threading
import zipfile

from services.account_commands import secret_digest
from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command)

_GITHUB_FIELDS = ("gh_backup_enabled", "gh_repo", "gh_token_enc",
                  "gh_retention_days")
_EMAIL_FIELDS = ("email_alerts", "alert_email", "smtp_host", "smtp_port",
                 "smtp_user", "smtp_password_enc", "bill_reminder_days",
                 "weekly_summary")
_INBOX_FIELDS = ("imap_host", "imap_user", "imap_app_password_enc")
# Never exported, next to every encrypted value (*_enc).
_PRIVATE_SETTINGS = {"smtp_user", "smtp_host", "smtp_port", "alert_email",
                     "imap_host", "imap_user"}


# ── Export ────────────────────────────────────────────────────────────────────

def export_tables(user_id: int) -> dict:
    """{name: DataFrame} of everything that the user owns, without empty tables."""
    import db
    import pandas as pd
    user_id = int(user_id)

    settings = {k: v for k, v in db.get_settings(user_id).items()
                if k not in _PRIVATE_SETTINGS and not k.endswith("_enc")}
    # The invite code is a shared membership secret.
    household = {k: v for k, v in (db.get_household_by_member(user_id) or {}).items()
                 if k != "invite_code"}
    tables = {
        "expenses": db.get_expenses(user_id, include_deleted=True),
        "income": db.get_income(user_id, include_deleted=True),
        "savings": db.get_savings(user_id, include_deleted=True),
        "term_deposits": db.get_savings_accounts(user_id, include_deleted=True),
        "budgets": db.get_budgets(user_id),
        "recurring": db.get_recurring(user_id),
        "big_purchases": db.get_big_purchases(user_id),
        "loans": db.get_loans(user_id),
        "holdings": db.get_holdings(user_id),
        "holding_prices": db.get_holding_prices(user_id),
        "audit_log": db.get_audit_log(user_id, limit=10000),
        "settings": pd.DataFrame([settings]),
        "household": pd.DataFrame([household] if household else []),
        "devices": pd.DataFrame(db.get_devices(user_id)),
        "milestones": pd.DataFrame(
            {"milestone_id": sorted(db.get_earned_milestone_ids(user_id))}),
        "sync_conflicts": pd.DataFrame(db.get_sync_conflicts(user_id)),
    }
    return {name: table for name, table in tables.items() if not table.empty}


def _xlsx(table) -> bytes:
    from utils import to_excel
    table = table.copy()
    for column in table.columns:  # Excel cells cannot hold lists or objects
        if table[column].dtype == object:
            table[column] = table[column].map(
                lambda v: json.dumps(v, default=str)
                if isinstance(v, (dict, list)) else v)
    return to_excel(table)


def export_xlsx(user_id: int, name: str) -> bytes:
    table = export_tables(user_id).get(name)
    if table is None:
        raise PlanCommandError(404, "EXPORT_NOT_FOUND",
                               "There is no data with this name.")
    return _xlsx(table)


def export_zip(user_id: int) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, table in export_tables(user_id).items():
            archive.writestr(f"{name}.xlsx", _xlsx(table))
    return buffer.getvalue()


# ── Backups and inbox ─────────────────────────────────────────────────────────

def _revision(settings: dict, fields: tuple[str, ...]) -> str:
    return canonical_request_hash({name: settings.get(name) for name in fields})


def data_view(user_id: int) -> dict:
    import db
    import github_backup
    from crypto import decrypt_str
    settings = db.get_settings(int(user_id))
    try:
        with open(os.path.join(db.BACKUP_DIR, ".last_backup"),
                  encoding="utf-8") as marker:
            last_backup = marker.read().strip()
    except OSError:
        last_backup = None
    return {
        "exports": [{"name": name, "rows": len(table)}
                    for name, table in export_tables(user_id).items()],
        "last_backup": last_backup,
        "last_backup_error": db.LAST_BACKUP_ERROR,
        "github": {
            "enabled": bool(settings["gh_backup_enabled"]),
            "repo": settings["gh_repo"] or "",
            "retention_days": int(settings["gh_retention_days"] or 14),
            "token_set": bool(decrypt_str(settings["gh_token_enc"] or "")),
            "running": github_backup._lock.locked(),
            "last_at": settings["gh_last_backup_at"],
            "last_status": settings["gh_last_status"],
            "last_error": settings["gh_last_error"],
            "revision": _revision(settings, _GITHUB_FIELDS)},
        "inbox": {
            "host": settings["imap_host"] or "",
            "user": settings["imap_user"] or "",
            "password_set": bool(decrypt_str(settings["imap_app_password_enc"] or "")),
            "revision": _revision(settings, _INBOX_FIELDS)},
        "email": {
            "enabled": bool(settings["email_alerts"]),
            "alert_email": settings["alert_email"] or "",
            "host": settings["smtp_host"] or "",
            "port": int(settings["smtp_port"] or 587),
            "user": settings["smtp_user"] or "",
            "password_set": bool(decrypt_str(settings["smtp_password_enc"] or "")),
            "reminder_days": (2 if settings["bill_reminder_days"] is None
                              else int(settings["bill_reminder_days"])),
            "weekly_summary": bool(settings["weekly_summary"]),
            "revision": _revision(settings, _EMAIL_FIELDS)}}


def save_connection(user_id: int, operation: str, updates: dict,
                    secret: str | None, *, fields: tuple[str, ...],
                    secret_field: str, host_field: str | None,
                    message: str, if_match: str | None,
                    idempotency_key: str | None) -> PlanOutcome:
    """Save the settings of an outside service. A blank ``secret`` keeps the
    stored one, unless the host changed: a stored password must not go to a
    server that it was not entered for."""
    import db
    from crypto import encrypt_str
    secret = (secret or "").strip()

    def execute(session, _prepared):
        settings = db.get_settings(int(user_id), session=session)
        check_revision(if_match, _revision(settings, fields), "SETTINGS")
        changes = dict(updates)
        if secret:
            changes[secret_field] = encrypt_str(secret)
        elif (host_field and settings[secret_field] and settings[host_field]
              and changes[host_field] != settings[host_field]):
            raise rejected("The server changed. Enter the password for the "
                           "new server.")
        db.save_settings(int(user_id), changes, session=session)
        return True, (), message

    return run_plan_command(
        user_id, operation,
        {**updates, "secret": secret_digest(secret) if secret else None},
        idempotency_key, prepare=lambda: None, execute=execute)


def save_github(user_id: int, *, enabled: bool, repo: str, retention_days: int,
                token: str | None, **kwargs) -> PlanOutcome:
    repo = repo.strip()
    if (repo or enabled) and (repo.count("/") != 1 or not all(repo.split("/"))):
        raise rejected("The repository must look like 'owner/name'.")
    return save_connection(
        user_id, "settings.github",
        {"gh_backup_enabled": enabled, "gh_repo": repo,
         "gh_retention_days": retention_days}, token,
        fields=_GITHUB_FIELDS, secret_field="gh_token_enc", host_field=None,
        message="GitHub backup configuration saved.", **kwargs)


def save_inbox(user_id: int, *, host: str, user: str, password: str | None,
               **kwargs) -> PlanOutcome:
    return save_connection(
        user_id, "settings.inbox",
        {"imap_host": host.strip(), "imap_user": user.strip()}, password,
        fields=_INBOX_FIELDS, secret_field="imap_app_password_enc",
        host_field="imap_host", message="Inbox settings saved.", **kwargs)


def save_email(user_id: int, *, enabled: bool, alert_email: str, host: str,
               port: int, user: str, password: str | None, reminder_days: int,
               weekly_summary: bool, **kwargs) -> PlanOutcome:
    alert_email, host, user = alert_email.strip(), host.strip(), user.strip()
    if enabled and not (alert_email and host and user):
        raise rejected("Fill in the address, the SMTP server and the account "
                       "to turn on email alerts.")
    return save_connection(
        user_id, "settings.email",
        {"email_alerts": enabled, "alert_email": alert_email,
         "smtp_host": host, "smtp_port": port, "smtp_user": user,
         "bill_reminder_days": reminder_days, "weekly_summary": weekly_summary},
        password, fields=_EMAIL_FIELDS, secret_field="smtp_password_enc",
        host_field="smtp_host", message="Email settings saved.", **kwargs)


def send_test_email(user_id: int, *, idempotency_key: str | None) -> PlanOutcome:
    """Send one email with the saved settings, before the transaction."""
    import db
    import notifications as mail
    from crypto import decrypt_str

    def prepare():
        settings = db.get_settings(int(user_id))
        password = decrypt_str(settings["smtp_password_enc"] or "")
        to = settings["alert_email"]
        if not (settings["smtp_host"] and settings["smtp_user"] and password and to):
            raise rejected("Save the address, the SMTP server, the account and "
                           "the password first.")
        ok, error = mail.send_email(
            settings["smtp_host"], int(settings["smtp_port"] or 587),
            settings["smtp_user"], password, to,
            "Test — Expense Tracker Notifications",
            mail._html_wrap("✅ Test Successful", "<p>Your email notifications "
                            "are set up correctly!</p>"))
        if not ok:
            raise PlanCommandError(502, "EMAIL_FAILED", f"Could not send: {error}")
        return to

    return run_plan_command(
        user_id, "settings.email_test", {}, idempotency_key, prepare=prepare,
        execute=lambda _session, to: (False, (), f"Test email sent to {to}."))


def backup_now(user_id: int, *, idempotency_key: str | None) -> PlanOutcome:
    def prepare():  # copies the whole file, so not inside the transaction
        from db import backup_db
        path = backup_db(force=True)
        if path is None:
            raise rejected("Backups are only available with the local SQLite "
                           "database.")
        return path

    return run_plan_command(
        user_id, "data.backup", {}, idempotency_key, prepare=prepare,
        execute=lambda _session, path: (False, (), f"Backup saved to {path}"))


def github_backup_now(user_id: int, *,
                      idempotency_key: str | None) -> PlanOutcome:
    """Start the upload in the background. The result is in ``data_view``."""
    import github_backup

    def prepare():
        try:
            github_backup._resolve_config(int(user_id))
        except RuntimeError as exc:
            raise rejected(str(exc)) from exc

    def execute(_session, _prepared):
        if github_backup._lock.locked():
            return False, (), "A backup is already running."
        threading.Thread(target=github_backup.run_github_backup,
                         args=(int(user_id),), name="gh-backup-manual",
                         daemon=True).start()
        return False, (), "Backup started."

    return run_plan_command(user_id, "data.github_backup", {}, idempotency_key,
                            prepare=prepare, execute=execute)
