"""
services/mail_poller.py — #26 E6 local IMAP poller.

Fetches UNSEEN emails from a user-configured IMAP inbox (app password stored
Fernet-encrypted in UserSettings), parses each through the SAME
mail_ingestion.parse_email_text pipeline as the paste flow, and returns
staging candidates tagged with their source email. Nothing books silently:
candidates go to the same Accept/Discard cards as pasted text.

Offline-safe by contract: any network/credentials problem degrades to an
empty candidate list plus a human-readable status string.
"""

from __future__ import annotations

import email
import imaplib
from email.header import decode_header, make_header


def is_configured(settings: dict | None) -> bool:
    s = settings or {}
    return bool(str(s.get("imap_host") or "").strip()
                and str(s.get("imap_user") or "").strip()
                and str(s.get("imap_app_password_enc") or "").strip())


class InboxError(Exception):
    """The inbox is not set up, or it could not be reached."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def fetch_unseen_emails(host: str, user: str, password: str,
                        limit: int = 10, timeout_s: int = 15,
                        mark_seen: bool = True) -> list[dict]:
    """Log in, fetch up to `limit` UNSEEN messages (marking them Seen, unless
    ``mark_seen`` is off), and return [{uid, subject, from_, text}]. Raises on
    connection errors -- callers catch and surface the message."""
    conn = imaplib.IMAP4_SSL(str(host), timeout=timeout_s)
    try:
        conn.login(str(user), str(password))
        conn.select("INBOX", readonly=False)
        status, data = conn.uid("SEARCH", "UNSEEN")
        if status != "OK":
            return []
        ids = (data[0] or b"").split()
        out: list[dict] = []
        for num in ids[-limit:]:
            # PEEK: a plain fetch would set the Seen flag by itself.
            status, msg_data = conn.uid("FETCH", num, "(BODY.PEEK[])")
            if status != "OK" or not msg_data or msg_data[0] is None:
                continue
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)
            subject = str(make_header(decode_header(
                msg.get("Subject", "") or "")))
            sender = str(make_header(decode_header(
                msg.get("From", "") or "")))
            body = _extract_text(msg)
            # mark as read so the next poll does not re-offer it
            if mark_seen:
                conn.uid("STORE", num, "+FLAGS", "\\Seen")
            out.append({"uid": num.decode(), "subject": subject, "from_": sender,
                        "text": subject + "\n" + body})
        return out
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def _extract_text(msg) -> str:
    """Best-effort plain-text body (first text/plain part; falls back to
    a stripped text/html)."""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8",
                        errors="replace")
                except Exception:
                    continue
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                try:
                    import re as _re
                    html = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8",
                        errors="replace")
                    return _re.sub(r"<[^>]+>", " ", html)
                except Exception:
                    continue
        return ""
    try:
        return msg.get_payload(decode=True).decode(
            msg.get_content_charset() or "utf-8", errors="replace")
    except Exception:
        return str(msg.get_payload() or "")


def _credentials(user_id: int) -> tuple[str, str, str]:
    """The user's IMAP host, account and app password."""
    import crypto
    from db import get_settings

    settings = get_settings(user_id) or {}
    if not is_configured(settings):
        raise InboxError("INBOX_NOT_CONFIGURED",
                         "Not configured -- add your IMAP host, user and app "
                         "password in Settings first.")
    password = crypto.decrypt_str(str(settings["imap_app_password_enc"]))
    if not password:
        raise InboxError("INBOX_NOT_CONFIGURED",
                         "Stored app password could not be decrypted -- "
                         "re-save it in Settings.")
    return settings["imap_host"], settings["imap_user"], password


def fetch_candidates(user_id: int, limit: int = 10) -> dict:
    """Desktop fetch: like ``poll_for_candidates``, but the emails stay
    unread, so a lost reply loses nothing. The client marks an email with
    ``mark_emails_seen`` once the user has handled its candidates.
    ``uids_without_candidates`` can be marked at once."""
    from services.mail_ingestion import parse_email_text

    host, user, password = _credentials(user_id)
    try:
        mails = fetch_unseen_emails(host, user, password, limit=limit,
                                    mark_seen=False)
    except Exception as exc:
        raise InboxError("INBOX_UNREACHABLE",
                         f"Could not read {host}: {exc}") from exc
    candidates, empty = [], []
    for mail in mails:
        found = parse_email_text(mail["text"])
        candidates += [{**item, "uid": mail["uid"],
                        "source_email": mail["subject"]} for item in found]
        if not found:
            empty.append(mail["uid"])
    return {"checked": len(mails), "candidates": candidates,
            "uids_without_candidates": empty}


def mark_emails_seen(user_id: int, uids: list[str]) -> None:
    """Mark emails of the inbox as read. A repeat has no further effect."""
    host, user, password = _credentials(user_id)
    try:
        conn = imaplib.IMAP4_SSL(str(host), timeout=15)
        try:
            conn.login(str(user), str(password))
            conn.select("INBOX", readonly=False)
            status, _ = conn.uid("STORE", ",".join(uids), "+FLAGS", "\\Seen")
        finally:
            conn.logout()
    except Exception as exc:
        raise InboxError("INBOX_UNREACHABLE",
                         f"Could not reach {host}: {exc}") from exc
    if status != "OK":
        raise InboxError("INBOX_UNREACHABLE",
                         f"{host} did not mark the emails as read.")


def poll_for_candidates(user_id: int, limit: int = 10) -> tuple[list[dict], str]:
    """Read this user's IMAP settings, pull unseen mail, and return
    (candidates, status_message). Never raises for configuration/network
    problems -- those come back as ([], reason)."""
    from services.mail_ingestion import parse_email_text

    try:
        host, user, password = _credentials(user_id)
    except InboxError as exc:
        return [], str(exc)
    try:
        mails = fetch_unseen_emails(host, user, password, limit=limit)
    except Exception as exc:
        return [], "Could not reach {}: {}".format(host, exc)
    candidates: list[dict] = []
    for m in mails:
        for cand in parse_email_text(m["text"]):
            cand["source_email"] = m["subject"]
            candidates.append(cand)
    if not mails:
        return [], "No unseen emails found."
    if not candidates:
        return [], ("Checked {} new email(s) -- no order amounts "
                    "recognized.").format(len(mails))
    return candidates, "Found candidates in {} new email(s).".format(len(mails))
