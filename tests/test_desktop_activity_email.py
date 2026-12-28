"""Order emails on the desktop Activity page (NJO-44). All mail is invented."""

import imaplib

import pytest

import db
from crypto import encrypt_str
from plan_client import code, signed_in
from services import mail_poller

ORDER = ("Subject: Your lamp order\r\nFrom: shop@example.test\r\n\r\n"
         "Thanks for your order on 2026-08-21.\r\n\r\n"
         "1 x Desk lamp 24.90\r\nTotal 24.90\r\n")
NEWS = "Subject: Hello\r\nFrom: a@example.test\r\n\r\nHow are you?\r\n"


class FakeImap:
    """An inbox as imaplib shows it, with the Seen flag per UID."""

    mails: dict = {}
    seen: set = set()

    def __init__(self, host, timeout=None):
        if host == "down.example.test":
            raise OSError("no route")

    def login(self, user, password):
        if password != "app-password":
            raise imaplib.IMAP4.error("login failed")

    def select(self, mailbox, readonly=False):
        return "OK", [b"1"]

    def logout(self):
        return "BYE", []

    def uid(self, command, *args):
        if command == "SEARCH":
            unseen = [uid for uid in self.mails if uid not in self.seen]
            return "OK", [" ".join(unseen).encode()]
        if command == "FETCH":
            uid, part = args[0].decode(), args[1]
            if "PEEK" not in part:
                self.seen.add(uid)
            if self.mails[uid] is None:
                return "OK", [b"1 (UID 1)"]
            return "OK", [(b"1", self.mails[uid].encode("latin-1"))]
        uids = args[0] if isinstance(args[0], str) else args[0].decode()
        self.seen.update(uids.split(","))
        return "OK", []


@pytest.fixture
def activity(monkeypatch):
    FakeImap.mails, FakeImap.seen = {"41": ORDER, "42": NEWS}, set()
    monkeypatch.setattr(mail_poller.imaplib, "IMAP4_SSL", FakeImap)
    with signed_in("activity_email", "/api/web/v1/activity") as client:
        db.save_settings(client.user_id, {
            "imap_host": "mail.example.test", "imap_user": "me@example.test",
            "imap_app_password_enc": encrypt_str("app-password")})
        yield client


def test_a_pasted_email_gives_candidates_and_books_nothing(activity):
    response = activity.send("POST", "/email/parse", {"text": ORDER})
    [item] = response.json()["candidates"]
    assert (item["amount"], item["date"], item["uid"]) == (24.9, "2026-08-21", None)
    assert db.get_expenses(activity.user_id).empty
    assert activity.send("POST", "/email/parse", {"text": "Hello"}
                         ).json() == {"candidates": []}
    assert activity.send("POST", "/email/parse", {"text": ""}).status_code == 422


def test_a_fetched_email_stays_unread_until_it_is_confirmed(activity):
    first = activity.send("POST", "/email/fetch").json()
    assert first["checked"] == 2
    assert [(item["uid"], item["source_email"]) for item in first["candidates"]] == [
        ("41", "Your lamp order")]
    assert first["uids_without_candidates"] == ["42"]
    assert FakeImap.seen == set()
    # A lost reply: the next fetch gives the same emails.
    assert activity.send("POST", "/email/fetch").json() == first

    for _ in range(2):
        assert activity.send("POST", "/email/seen", {"uids": ["41", "42"]}
                             ).status_code == 204
    assert activity.send("POST", "/email/fetch").json()["checked"] == 0


@pytest.mark.parametrize("poll", ["desktop", "legacy"])
def test_an_unreadable_email_does_not_stop_the_others(activity, poll):
    body = "Order on 2026-08-21\r\n\r\n1 x Caf\xe9 lamp 24.90\r\nTotal 24.90\r\n"
    unknown = "Content-Type: text/plain; charset=foo-bar\r\n"
    FakeImap.mails = {
        "1": "Subject: =?foo-bar?B?aGVsbG8=?=\r\nFrom: =?foo-bar?B?aA==?=\r\n\r\nHi\r\n",
        "2": None,  # removed between the search and the fetch
        "3": f"Subject: Caf\xe9\r\n{unknown}Content-Transfer-Encoding: 8bit\r\n\r\n{body}",
        "4": "Subject: Two parts\r\nContent-Type: multipart/mixed; boundary=b\r\n\r\n"
             f"--b\r\n{unknown}\r\n{body}\r\n--b--\r\n",
        "5": "Content-Type: multipart/mixed; boundary=b\r\n\r\nno parts\r\n",
        "6": ORDER}
    if poll == "legacy":
        candidates, _ = mail_poller.poll_for_candidates(activity.user_id)
        assert [item["amount_eur"] for item in candidates] == [24.9] * 3
        return
    response = activity.send("POST", "/email/fetch")
    assert response.status_code == 200, response.text
    assert [item["uid"] for item in response.json()["candidates"]] == ["3", "4", "6"]
    assert response.json()["uids_without_candidates"] == ["1", "5"]


def test_only_numbers_reach_the_mail_server(activity):
    for uid in ("1:*", "4 5", "", "7\r\nX"):
        assert activity.send("POST", "/email/seen", {"uids": [uid]}).status_code == 422


def test_inbox_problems_have_a_clear_error(activity):
    db.save_settings(activity.user_id, {"imap_host": "down.example.test"})
    for path, body in (("fetch", None), ("seen", {"uids": ["41"]})):
        assert code(activity.send("POST", f"/email/{path}", body)) == (
            502, "INBOX_UNREACHABLE")
    db.save_settings(activity.user_id, {"imap_app_password_enc": "broken"})
    assert code(activity.send("POST", "/email/fetch")) == (
        422, "INBOX_NOT_CONFIGURED")
    db.save_settings(activity.user_id, {"imap_host": ""})
    assert code(activity.send("POST", "/email/fetch")) == (
        422, "INBOX_NOT_CONFIGURED")


def test_the_legacy_poll_still_marks_emails_as_read(activity):
    candidates, status = mail_poller.poll_for_candidates(activity.user_id)
    assert [item["amount_eur"] for item in candidates] == [24.9]
    assert "2 new email" in status
    assert FakeImap.seen == {"41", "42"}


def test_the_routes_need_the_csrf_token(activity):
    activity.csrf = "wrong"
    assert activity.send("POST", "/email/fetch").status_code == 403
