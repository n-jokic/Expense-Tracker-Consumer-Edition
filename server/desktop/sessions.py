"""Short-lived loopback web sessions for the native desktop client."""

from dataclasses import dataclass
import hashlib
import hmac
import os
import secrets
import threading
import time

SESSION_COOKIE = "expense_tracker_session"


@dataclass(frozen=True)
class SessionRecord:
    user_id: int
    csrf_token: str
    expires_at: float


class DesktopSessionStore:
    """In-memory sessions; restarting the local server logs the client out."""

    def __init__(self, startup_secret: str | None = None,
                 session_ttl_seconds: int = 12 * 60 * 60) -> None:
        self.startup_secret = startup_secret or os.environ.get(
            "EXPENSE_TRACKER_DESKTOP_SECRET") or secrets.token_urlsafe(32)
        self.session_ttl_seconds = session_ttl_seconds
        self._bootstraps: dict[str, float] = {}
        self._sessions: dict[str, SessionRecord] = {}
        self._lock = threading.Lock()

    def _prune(self) -> None:
        now = time.monotonic()
        self._bootstraps = {token: expiry for token, expiry in self._bootstraps.items()
                            if expiry > now}
        self._sessions = {token: record for token, record in self._sessions.items()
                          if record.expires_at > now}

    def exchange(self, secret: str) -> str | None:
        if not isinstance(secret, str) or not hmac.compare_digest(
                hashlib.sha256(secret.encode()).digest(),
                hashlib.sha256(self.startup_secret.encode()).digest()):
            return None
        with self._lock:
            self._prune()
            token = secrets.token_urlsafe(32)
            self._bootstraps[token] = time.monotonic() + 300
            return token

    def consume_bootstrap(self, token: str | None) -> bool:
        return self.consume_bootstrap_after_auth(token)

    def consume_bootstrap_after_auth(self, token: str | None) -> bool:
        with self._lock:
            self._prune()
            if not token or token not in self._bootstraps:
                return False
            del self._bootstraps[token]
            return True

    def get_bootstrap(self, token: str | None) -> str | None:
        with self._lock:
            self._prune()
            return token if token and token in self._bootstraps else None

    def issue(self, user_id: int) -> tuple[str, str]:
        with self._lock:
            self._prune()
            token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(32)
            self._sessions[token] = SessionRecord(
                user_id=int(user_id), csrf_token=csrf_token,
                expires_at=time.monotonic() + self.session_ttl_seconds)
            return token, csrf_token

    def get(self, token: str | None) -> SessionRecord | None:
        with self._lock:
            self._prune()
            return self._sessions.get(token) if token else None

    def valid_csrf(self, token: str | None, csrf_token: str | None) -> bool:
        record = self.get(token)
        return bool(record and csrf_token and hmac.compare_digest(
            record.csrf_token, csrf_token))

    def revoke(self, token: str | None) -> None:
        with self._lock:
            if token:
                self._sessions.pop(token, None)

    def revoke_user(self, user_id: int, keep: str | None = None) -> None:
        """End every session of one user, except the one with token ``keep``."""
        with self._lock:
            self._sessions = {token: record for token, record
                              in self._sessions.items()
                              if record.user_id != int(user_id)
                              or token == keep}
