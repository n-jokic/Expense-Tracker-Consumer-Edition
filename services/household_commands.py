"""services/household_commands.py — idempotent desktop household mutations (5G-G2).

Service-owned wrapper around db's household delegates (db.py:3874-4197:
create_household / join_household / leave_household / kick_household_member /
save_share_prefs / regenerate_invite_code) for the desktop Household
endpoints. The structure mirrors services/savings_commands.py (which followed
services/budget_commands.py), so the HTTP layer never touches sessions, ORM
rows, or db internals (service-owned-writes law): claim-first durable
idempotency via services/idempotency.py, SEPARATE_TXN claims, and
run_idempotent's DEFAULT release_on_error=True for EVERY wrapper — the 5E-0b
engine invariant. Each delegate below is all-or-nothing (deterministic guards
raise in-session before any write; the write commits in the delegate's own
transaction), so a PRE-commit failed attempt gives the key back burn-safely
and a same-key retry re-executes into the SAME rejection; a failure past the
_PostCommitGuard's latch (the delegate's write-carrying commit — kick and
save_share_prefs commit explicitly and bump member revisions after it — or a
successful execute return) NEVER releases: the same-key retry replays as 409
IDEMPOTENCY_UNKNOWN_OUTCOME instead of re-running against moved state.
rename_goal's release_on_error=False shape is deliberately NOT copied (no
household delegate needs it).

NO revision parameters exist on any household delegate (membership_revision
is bumped by the delegates themselves and is never client-supplied), so
optimistic-concurrency (revision) checks are NOT implemented on this
surface — the gap is reported to the coordinator instead of inventing schema
changes. HouseholdOutcome.revision stays None; GET /household carries the
authoritative membership_revision.

Share prefs are HOUSEHOLD-level and owner-only (db.save_share_prefs guards
"Only the household owner can change sharing settings."), not per-member:
the GET /household view exposes the household's merged config and the
mutations apply the owner's partial update, exactly as the legacy page does
(app_pages/household.py).

Legacy parity anchors (app_pages/household.py):
* create is blocked while a member of any household ("Leave the current
  household before creating another."); the invite code is shown to the
  creator after the write.
* join normalizes the code (strip + upper) inside the delegate; an unknown
  code is the legacy form error "Invalid invite code. Please check and try
  again." — surfaced as the typed 404 INVALID_INVITE_CODE.
* the invite code persists and is visible to ALL members (legacy always
  renders it); regenerate rotates it for every member (the delegate has no
  owner gate — any member may rotate, legacy parity) and revokes the old
  code.
* owner-leave hands ownership to the next-lowest member id and the household
  survives; the last member leaving dissolves it (db.leave_household).
* kick is owner-only; the owner cannot be kicked ("Owners cannot kick
  themselves — use Leave."); kick guards carry the delegate's exact
  messages, PermissionError guards map to 403 HOUSEHOLD_FORBIDDEN.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring savings_commands' scopes).
CREATE_OPERATION = "household.create"
JOIN_OPERATION = "household.join"
LEAVE_OPERATION = "household.leave"
KICK_OPERATION = "household.kick"
SHARE_PREFS_OPERATION = "household.share_prefs"
INVITE_REGENERATE_OPERATION = "household.invite_regenerate"

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your household membership, then retry "
               "with a NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class HouseholdCommandError(Exception):
    """A household command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "household command rejected")
        self.detail = dict(detail)


class HouseholdNotFound(HouseholdCommandError):
    status = 404


class HouseholdForbidden(HouseholdCommandError):
    status = 403


class HouseholdConflict(HouseholdCommandError):
    status = 409


class InvalidInviteCode(HouseholdCommandError):
    status = 404


class HouseholdRejected(HouseholdCommandError):
    status = 422


class HouseholdIdempotencyConflict(HouseholdCommandError):
    status = 409


class HouseholdIdempotencyInvalid(HouseholdCommandError):
    status = 400


class HouseholdIdempotencyUnknownOutcome(HouseholdCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: HouseholdIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: HouseholdIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: HouseholdIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one household operation scope (SEPARATE_TXN claim +
    release-on-failure: every delegated command below is all-or-nothing, so
    a failed attempt is always burn-safe — PRE-commit failures release;
    POST-commit failures keep the claim per the engine's 5E-0b latch)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class HouseholdOutcome:
    """Detached write result (safe to hold after commit / to replay).

    ``revision`` is always None: no household delegate carries a revision
    parameter, so there is no optimistic-concurrency value to return —
    membership_revision is read fresh via GET /household. ``invite_code`` is
    populated where the operation makes the code relevant (create / join /
    regenerate) and None elsewhere; ``message`` carries the legacy success
    wording so a keyed replay renders the identical response.
    """

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    invite_code: str | None = None
    message: str | None = None


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON, allow_nan=False).

    Identical composition to savings/budget commands: the hash covers only
    what the client sent (name / invite code / member id / prefs dict), so a
    retry with the same payload is a REPLAY even if household state moved.
    """
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> HouseholdOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN.

    The cache is the shared ``{"changed", "revision", "affected_ids"}`` shape
    plus the household-specific ``invite_code`` / ``message`` strings (the
    documented richer-payload variance, as with dashboards); the base shape
    is validated by the engine's decoder, the two optional strings here.
    """
    base = _engine(CREATE_OPERATION).decode_stored(raw)
    for field in ("invite_code", "message"):
        value = raw.get(field)
        if value is not None and not isinstance(value, str):
            raise HouseholdIdempotencyUnknownOutcome(dict(_UNKNOWN_DETAIL))
    return HouseholdOutcome(changed=base.changed,
                            revision=base.revision,
                            affected_ids=base.affected_ids,
                            invite_code=raw.get("invite_code"),
                            message=raw.get("message"))


def _outcome_and_cache(result: HouseholdOutcome) -> tuple[HouseholdOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    return result, {"changed": result.changed, "revision": result.revision,
                    "affected_ids": list(result.affected_ids),
                    "invite_code": result.invite_code,
                    "message": result.message}


def _map_delegate_error(exc: Exception) -> Exception | None:
    """db delegate guards → wire-ready typed rejections (EXACT messages).

    PermissionError guards (owner-only kick / share-prefs) map to 403
    HOUSEHOLD_FORBIDDEN; the known ValueError guards keep their legacy
    wording verbatim under their natural status; anything else re-raises
    raw (the scaffold's release still applies).
    """
    if isinstance(exc, PermissionError):
        return HouseholdForbidden({
            "code": "HOUSEHOLD_FORBIDDEN", "message": str(exc)})
    if isinstance(exc, ValueError):
        message = str(exc)
        if message == "Leave the current household before creating another.":
            return HouseholdConflict({
                "code": "ALREADY_IN_HOUSEHOLD", "message": message})
        if message == "Household not found.":
            return HouseholdNotFound({
                "code": "HOUSEHOLD_NOT_FOUND", "message": message})
        if message == "User not found.":
            return HouseholdNotFound({
                "code": "USER_NOT_FOUND", "message": message})
        if message == "You don't belong to a household.":
            # Same no-membership state as the wrapper-resolved guards in
            # share_prefs / regenerate_invite — one envelope for one state.
            return HouseholdNotFound({
                "code": "HOUSEHOLD_NOT_FOUND", "message": message})
        return HouseholdRejected({
            "code": "MUTATION_REJECTED", "message": message})
    return None


def _member_household_id(user_id: int) -> int:
    """The caller's household id or the legacy no-membership guard (the
    delegate message db.kick_household_member uses for the same state)."""
    import db as db_module
    info = db_module.get_household_by_member(int(user_id))
    if not info or info.get("id") is None:
        raise HouseholdNotFound({
            "code": "HOUSEHOLD_NOT_FOUND",
            "message": "You don't belong to a household."})
    return int(info["id"])


# ── Commands ──────────────────────────────────────────────────────────────────

def create(user_id: int, *, name: str,
           idempotency_key: str | None = None) -> HouseholdOutcome:
    """Create a household for a user with none (db.create_household, which
    mints the invite code, stamps owner_id and the default share prefs, and
    bumps membership_revision to 1 itself). An empty/whitespace name is the
    legacy form guard ("Please enter a household name."); joining while
    still a member of another household is the delegate's
    ALREADY_IN_HOUSEHOLD conflict with its exact message."""
    payload = {"name": name}

    def _validate() -> str:
        clean = str(name or "").strip()
        if not clean:
            raise HouseholdRejected({
                "code": "MUTATION_REJECTED",
                "message": "Please enter a household name."})
        return clean

    def _execute(clean: str) -> HouseholdOutcome:
        import db as db_module
        household_id, code = db_module.create_household(int(user_id), clean)
        return HouseholdOutcome(
            changed=True, revision=None,
            affected_ids=(str(int(household_id)),),
            invite_code=str(code),
            message="Household created!")

    return run_idempotent(
        _engine(CREATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def join(user_id: int, *, invite_code: str,
         idempotency_key: str | None = None) -> HouseholdOutcome:
    """Join a household by invite code (db.join_household: strip+upper
    normalization, dashboard demotion, owner transfer and old-household
    dissolution are ALL the delegate's own semantics). An unknown code is
    the legacy form error as a typed 404 — a deterministic PRE-commit
    rejection, so a keyed failed attempt releases and the same-key retry
    rejects again (pinned)."""
    payload = {"invite_code": invite_code}

    def _execute(_validated) -> HouseholdOutcome:
        import db as db_module
        joined = bool(db_module.join_household(int(user_id),
                                               str(invite_code)))
        if not joined:
            raise InvalidInviteCode({
                "code": "INVALID_INVITE_CODE",
                "message": "Invalid invite code. Please check and try again."})
        info = db_module.get_household_by_member(int(user_id)) or {}
        household_id = info.get("id")
        code = info.get("invite_code")
        return HouseholdOutcome(
            changed=True, revision=None,
            affected_ids=(str(int(household_id)),)
            if household_id is not None else (),
            invite_code=str(code) if code else None,
            message="Joined household!")

    return run_idempotent(
        _engine(JOIN_OPERATION), int(user_id), payload, idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def leave(user_id: int, *,
          idempotency_key: str | None = None) -> HouseholdOutcome:
    """Leave the current household (db.leave_household: owner-leave hands
    ownership to the next-lowest member; the last member leaving dissolves
    the household). Only a missing user row makes the delegate return
    False — surfaced as the delegate's own USER_NOT_FOUND wording."""
    payload = {}

    def _execute(_validated) -> HouseholdOutcome:
        import db as db_module
        left = bool(db_module.leave_household(int(user_id)))
        if not left:
            raise HouseholdNotFound({
                "code": "USER_NOT_FOUND", "message": "User not found."})
        return HouseholdOutcome(
            changed=True, revision=None, affected_ids=(),
            message="You left the household.")

    return run_idempotent(
        _engine(LEAVE_OPERATION), int(user_id), payload, idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def kick(user_id: int, *, member_id: int,
         idempotency_key: str | None = None) -> HouseholdOutcome:
    """Owner-only removal (db.kick_household_member, exact guard messages:
    "You don't belong to a household." / "Household not found." /
    "Only the household owner can remove members." (403) / "Owners cannot
    kick themselves — use Leave." / "That person isn't a member of your
    household."). The delegate clears membership, re-homes the kicked
    member's household dashboards, bumps EVERY member's revision, and
    returns the kicked display name for the legacy toast wording."""
    payload = {"member_id": int(member_id)}

    def _execute(_validated) -> HouseholdOutcome:
        import db as db_module
        name = db_module.kick_household_member(int(user_id), int(member_id))
        return HouseholdOutcome(
            changed=True, revision=None,
            affected_ids=(str(int(member_id)),),
            message=f"{name} removed from the household.")

    return run_idempotent(
        _engine(KICK_OPERATION), int(user_id), payload, idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def save_share_prefs(user_id: int, *, prefs: dict,
                     idempotency_key: str | None = None) -> HouseholdOutcome:
    """Owner-only partial update of the household sharing config
    (db.save_share_prefs: unknown areas and ``expenses`` are skipped —
    expenses stay editable — an invalid level raises the delegate's exact
    f-string guard, and a no-change update returns changed=False). The
    household id is resolved from the caller's membership; without one this
    is the 404 "You don't belong to a household." guard."""
    payload = {"prefs": dict(prefs or {})}

    def _validate() -> int:
        return _member_household_id(int(user_id))

    def _execute(household_id: int) -> HouseholdOutcome:
        import db as db_module
        changed = bool(db_module.save_share_prefs(
            int(household_id), int(user_id), dict(prefs or {})))
        return HouseholdOutcome(
            changed=changed, revision=None,
            affected_ids=(str(household_id),) if changed else (),
            message=("Sharing updated for everyone." if changed
                     else "Sharing settings unchanged."))

    return run_idempotent(
        _engine(SHARE_PREFS_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def regenerate_invite(user_id: int, *,
                      idempotency_key: str | None = None) -> HouseholdOutcome:
    """Rotate the household's invite code, revoking the old one
    (db.regenerate_invite_code — any member may rotate, legacy parity: the
    legacy page renders the button to every member). Without a membership
    this is the 404 "You don't belong to a household." guard (the legacy
    button only renders for members)."""
    payload = {}

    def _validate() -> int:
        return _member_household_id(int(user_id))

    def _execute(household_id: int) -> HouseholdOutcome:
        import db as db_module
        code = db_module.regenerate_invite_code(int(user_id))
        if not code:
            raise HouseholdNotFound({
                "code": "HOUSEHOLD_NOT_FOUND",
                "message": "You don't belong to a household."})
        return HouseholdOutcome(
            changed=True, revision=None,
            affected_ids=(str(household_id),),
            invite_code=str(code),
            message="Invite code rotated — the old one no longer works.")

    return run_idempotent(
        _engine(INVITE_REGENERATE_OPERATION), int(user_id), payload,
        idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


# ── Reads ─────────────────────────────────────────────────────────────────────

def household_view(user_id: int) -> dict | None:
    """Read model for GET /household: the caller's household with the
    5G-G2 enrichment (decision 3) — owner_id, invite_code (legacy parity:
    the code is always visible to members) and the household's merged share
    prefs — plus the member list. Read-only, no bump; None when the user
    has no household."""
    import db as db_module
    info = db_module.get_household_by_member(int(user_id))
    if not info:
        return None
    household_id = int(info["id"])
    from db import Household, get_session
    with get_session() as s:
        row = s.query(Household).filter(Household.id == household_id).first()
        owner_id = int(row.owner_id) if row is not None \
            and row.owner_id is not None else None
    members = db_module.get_household_members(household_id)
    expenses = db_module.get_household_expenses(household_id)
    by_category = (expenses.groupby("category")["amount_eur"].sum()
                   .sort_values(ascending=False))
    by_member = expenses.groupby("user_id")["amount_eur"].sum()
    return {
        "id": household_id,
        "name": str(info.get("name") or ""),
        "invite_code": info.get("invite_code"),
        "membership_revision": max(int(info.get("membership_revision") or 0), 0),
        "owner_id": owner_id,
        "share_prefs": dict(db_module.get_share_prefs(household_id) or {}),
        "members": members,
        "spending_by_category": [
            {"category": str(category), "amount_eur": float(amount)}
            for category, amount in by_category.items()],
        "spending_by_member": [
            {"member_id": int(m["id"]),
             "amount_eur": float(by_member.get(m["id"], 0.0))}
            for m in members],
    }
