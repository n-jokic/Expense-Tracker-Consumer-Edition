"""
services/undo.py — reversible command framework (#26 E1).

A mutation command may return a CommandResultWithUndo carrying an UndoToken.
Tokens live in a small in-process registry (single-user local app): the ask
page reads the newest tokens for the user to render Undo cards; execute_undo
dispatches to the inverse command registered in services.commands.

Legacy inverse commands remain idempotent. Desktop expense tokens are marked
single-use and carry the expense version they were issued against, so a retry
cannot overwrite a newer edit.

Known limitation (documented in plan.md and in-app): gamification side
effects (milestones, fun-money bonuses) are NOT clawed back by an undo —
they re-evaluate naturally on the next load.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

log = logging.getLogger("services.undo")

UNDO_TTL_DAYS = 30
_MAX_TRACKED = 200          # bound memory; oldest tokens drop first


@dataclass(frozen=True)
class UndoToken:
    token_id: str
    inverse_command: str            # key in services.commands.UNDO_COMMANDS
    inverse_args: dict = field(default_factory=dict)
    description: str = ""
    expires_at: datetime | None = None
    single_use: bool = False

    def expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        now = now or datetime.utcnow()
        def _naive_utc(value):
            return (value.astimezone(timezone.utc).replace(tzinfo=None)
                    if value.tzinfo is not None else value)
        return _naive_utc(now) >= _naive_utc(self.expires_at)

    def to_dict(self) -> dict:
        def _json_value(value):
            if isinstance(value, datetime):
                return value.isoformat()
            if isinstance(value, dict):
                return {str(key): _json_value(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [_json_value(item) for item in value]
            return value

        return {
            "token_id": self.token_id,
            "inverse_command": self.inverse_command,
            "inverse_args": _json_value(self.inverse_args),
            "description": self.description,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "single_use": bool(self.single_use),
        }

    @classmethod
    def from_dict(cls, value: dict) -> "UndoToken":
        expires_at = value.get("expires_at")
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if expires_at.tzinfo is not None:
                expires_at = expires_at.astimezone(timezone.utc).replace(tzinfo=None)
        return cls(
            token_id=str(value.get("token_id") or ""),
            inverse_command=str(value.get("inverse_command") or ""),
            inverse_args=dict(value.get("inverse_args") or {}),
            description=str(value.get("description") or ""),
            expires_at=expires_at,
            single_use=bool(value.get("single_use", False)),
        )


def make_undo_token(inverse_command: str, inverse_args: dict | None,
                    description: str = "", *, single_use: bool = False) -> UndoToken:
    """Build a token that expires in UNDO_TTL_DAYS days."""
    return UndoToken(
        token_id=str(uuid.uuid4()),
        inverse_command=str(inverse_command),
        inverse_args=dict(inverse_args or {}),
        description=str(description or ""),
        expires_at=datetime.utcnow() + timedelta(days=UNDO_TTL_DAYS),
        single_use=bool(single_use),
    )


# token_id -> UndoToken. Module-level on purpose: survives Streamlit reruns
# within one process; a restart simply forfeits undo offers (safe direction).
_REGISTRY: dict[str, UndoToken] = {}
_ORDER: list[str] = []
_CONSUMED: set[str] = set()
_CONSUMED_OWNERS: dict[str, int] = {}
_COMPLETED: set[str] = set()
_CONSUMED_OUTCOMES: dict[str, dict] = {}
_KEYED_UNDOS: dict[tuple, str] = {}
_LOCK = threading.RLock()


def register_token(token: UndoToken) -> UndoToken:
    with _LOCK:
        if token.token_id in _CONSUMED:
            return token
        # prune expired first so the cap applies to live offers only
        for tid in [t for t in _ORDER]:
            tok = _REGISTRY.get(tid)
            if tok is not None and tok.expired():
                _REGISTRY.pop(tid, None)
                _ORDER.remove(tid)
        if token.token_id in _REGISTRY:
            try:
                _ORDER.remove(token.token_id)
            except ValueError:
                pass
        _REGISTRY[token.token_id] = token
        _ORDER.append(token.token_id)
        while len(_ORDER) > _MAX_TRACKED:
            old = _ORDER.pop(0)
            _REGISTRY.pop(old, None)
    return token


def consumed_for_user(token_id: str, user_id: int) -> bool:
    """True when THIS user already consumed the token (409 UNDO_USED)."""
    owner = _CONSUMED_OWNERS.get(str(token_id))
    return owner is not None and int(owner) == int(user_id)


def get_token(token_id: str) -> UndoToken | None:
    with _LOCK:
        tok = _REGISTRY.get(str(token_id))
        if tok is None:
            return None
        if tok.expired():
            _REGISTRY.pop(tok.token_id, None)
            try:
                _ORDER.remove(tok.token_id)
            except ValueError:
                pass
            return None
        return tok


def latest_tokens_for_user(user_id: int, limit: int = 3) -> list[UndoToken]:
    """Newest-first live tokens belonging to this user's recent mutations.

    Tokens record their owner inside inverse_args (every inverse command
    takes user_id), so ownership is enforced at dispatch time too."""
    out: list[UndoToken] = []
    with _LOCK:
        for tid in reversed(_ORDER):
            tok = get_token(tid)
            if tok is None:
                continue
            if int((tok.inverse_args or {}).get("user_id", -1)) == int(user_id):
                out.append(tok)
                if len(out) >= max(1, int(limit)):
                    break
    return out


def _burn(token_id: str, outcome: dict) -> None:
    """Consume a single-use token and remember its outcome for replays."""
    tid = str(token_id)
    _REGISTRY.pop(tid, None)
    try:
        _ORDER.remove(tid)
    except ValueError:
        pass
    _CONSUMED.add(tid)
    _CONSUMED_OWNERS[tid] = outcome.get("actor_id")
    if outcome.get("ok"):
        _COMPLETED.add(tid)
    _CONSUMED_OUTCOMES[tid] = outcome
    if outcome.get("key") is not None:
        _KEYED_UNDOS[(outcome.get("actor_id"), outcome["key"])] = tid


def execute_undo(token_id: str, idempotency_key: str | None = None,
                 actor_id: int | None = None) -> "UndoOutcome":
    """Dispatch a stored token to its inverse command.

    Legacy (non single-use) tokens stay live: their inverse commands are
    idempotent, so re-submitting the same token is a harmless no-op.
    Desktop tokens are single_use: the first successful undo consumes the
    offer — a replay WITH the same idempotency key returns the stored
    outcome byte-identically, any other reuse is rejected (UNDO_USED /
    IDEMPOTENCY_CONFLICT)."""
    from services.commands import UNDO_COMMANDS, CommandError, UndoConflict

    tid = str(token_id)
    with _LOCK:
        tok = get_token(tid)
        if tok is None:
            if tid in _CONSUMED:
                if idempotency_key is not None:
                    rec = _CONSUMED_OUTCOMES.get(tid) or {}
                    if tid in _COMPLETED and rec.get("key") == idempotency_key:
                        return UndoOutcome(
                            ok=bool(rec.get("ok", True)),
                            changed=bool(rec.get("changed")),
                            revision=rec.get("revision"),
                            message=str(rec.get("message", "")),
                            code=rec.get("code"))
                    keyed = _KEYED_UNDOS.get((actor_id, idempotency_key))
                    if keyed is not None and keyed != tid:
                        return UndoOutcome(
                            ok=False, changed=False, code="IDEMPOTENCY_CONFLICT",
                            message=("This idempotency key was used for a "
                                     "different request."))
                owner = _CONSUMED_OWNERS.get(tid)
                return UndoOutcome(
                    ok=False, changed=False, code="UNDO_USED",
                    message=("This undo action was already used."
                             if owner is None or int(owner) == int(actor_id or -1)
                             else "This undo offer expired or was already used."))
            return UndoOutcome(ok=False, changed=False,
                               message="This undo offer expired or was already used.")
        fn = UNDO_COMMANDS.get(tok.inverse_command)
        if fn is None:
            log.warning("undo: unknown inverse command %s", tok.inverse_command)
            return UndoOutcome(ok=False, changed=False,
                               message="Undo is unavailable for this action.")
        try:
            args = dict(tok.inverse_args)
            if not tok.single_use:
                # Legacy tokens keep the idempotent no-op contract; only
                # single-use (desktop) tokens carry the optimistic version
                # their inverse must verify before re-applying.
                args.pop("expected_updated_at", None)
                args.pop("expected_is_deleted", None)
            res = fn(**args)
        except UndoConflict as exc:
            return UndoOutcome(ok=False, changed=False, message=str(exc),
                               code="UNDO_STALE")
        except CommandError as e:
            return UndoOutcome(ok=False, changed=False, message=str(e),
                               code=getattr(e, "code", None) or "UNDO_FAILED")
        except Exception as e:                   # pragma: no cover - defensive
            log.warning("undo %s failed: %s", tok.inverse_command, e)
            return UndoOutcome(ok=False, changed=False,
                               message="The undo could not be applied.",
                               code="UNDO_FAILED")
        msg = ("Undone." if res.changed else "Nothing to change — already undone.")
        if tok.single_use:
            owner = (int(actor_id) if actor_id is not None
                     else (tok.inverse_args or {}).get("user_id"))
            _burn(tid, {"actor_id": owner, "key": idempotency_key,
                        "ok": True, "changed": bool(res.changed),
                        "revision": res.revision, "message": msg})
        return UndoOutcome(ok=True, changed=bool(res.changed),
                           revision=res.revision, message=msg)


@dataclass(frozen=True)
class UndoOutcome:
    ok: bool
    changed: bool
    revision: int | None = None
    message: str = ""
    code: str | None = None
