"""services/savings_commands.py — idempotent desktop savings money flows (5D-1).

Service-owned wrapper around the FIN-04 money-flow commands in
services/commands.py (deposit_to_goal / withdraw_from_goal /
soft_delete_goal_checked / restore_savings_row_checked) and db's goal-wide
rename_savings_goal for the desktop Plan savings endpoints. The structure is
copied verbatim from services/budget_commands.py (which followed
services/receipt_commands.py), so the HTTP layer never touches sessions, ORM
rows, or db internals (service-owned-writes law): claim-first durable
idempotency via services/idempotency.py, SEPARATE_TXN claims,
RELEASE_ON_FAILURE (every delegated command is all-or-nothing — it validates
before writing and rolls back on failure — so a failed attempt gives the key
back burn-safely).

FX truth stays server-side: the CLIENT payload (native amount + currency
code) is hashed (allow_nan=False), the EUR values are converted here with
the user's rates and never enter the idempotency hash — an exchange-rate
change between retries keeps a retry a REPLAY, not a conflict.

REQUIRED-B (5A-2 divergence class): sync_core._DERIVED_PAIRS includes
``"savings": (("deposited", "deposited_eur"),)`` — _recompute_derived_eur
rewrites deposited_eur = to_eur(deposited, currency) whenever the triple is
touched. The legacy Streamlit caller stores withdrawals with
deposited=-amount_eur (the EUR value in the NATIVE field), which a sync
recompute would silently double-convert. The desktop withdraw therefore
passes deposited=-native_amount so the stored
(deposited, currency, deposited_eur) triple is consistent; the legacy
caller keeps byte-identical behavior via the new optional parameter.

Legacy parity anchors (app_pages/savings.py):
* create = FIRST DEPOSIT (the entry form's "first deposit creates the
  goal", savings.py:467-569): target/rate are stamped on the first row via
  deposit_to_goal's target_eur/interest_rate.
* deposit/withdraw carry the goal's current target and rate forward
  (deposit_dialog savings.py:87-127 passes tgt_eur/rate of the goal), so
  the derived-chain summary (get_savings_summary reads the LAST row) keeps
  its configuration across new entries.
* depositing under a name with no live rows is ALLOWED — resurrecting an
  archived name is an intentional user flow (the legacy goal picker offers
  names of non-live goals, savings.py:468).
* rename guards mirror db.rename_savings_goal's case-insensitive clash
  check (db.py:2832-2845, Savings + SavingsAccount, live rows only).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from domain.money import (MAX_AMOUNT, SUPPORTED_CURRENCIES, get_rates,
                          to_eur)
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring budget_commands' three scopes).
CREATE_OPERATION = "plan.savings_create"
RENAME_OPERATION = "plan.savings_rename"
ARCHIVE_OPERATION = "plan.savings_archive"
DEPOSIT_OPERATION = "plan.savings_deposit"
WITHDRAW_OPERATION = "plan.savings_withdraw"
RESTORE_OPERATION = "plan.savings_restore"

# Per-row money ceiling (commands.py rejects beyond the pool anyway; this is
# the MAX_AMOUNT wire cap the legacy number inputs enforce) and the goal
# target ceiling. Both apply AFTER user-rate conversion and share the same
# (0, MAX_AMOUNT] EUR cap: the desktop wire surface validates every
# post-conversion amount against the one money ceiling (pinned by
# test_create_goal_caps_after_conversion), unlike the legacy form whose
# target input maxes at MAX_SAVINGS_TARGET.
MAX_DEPOSIT_EUR = float(MAX_AMOUNT)
MAX_GOAL_TARGET_EUR = float(MAX_AMOUNT)

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your savings, then retry with a NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class SavingsCommandError(Exception):
    """A savings command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "savings command rejected")
        self.detail = dict(detail)


class GoalNameTaken(SavingsCommandError):
    status = 409


class GoalNotFound(SavingsCommandError):
    status = 404


class GoalNotEmpty(SavingsCommandError):
    status = 422


class UnsupportedCurrency(SavingsCommandError):
    status = 422


class SavingsRejected(SavingsCommandError):
    status = 422


class InsufficientFundsRejected(SavingsCommandError):
    status = 422


class SavingsIdempotencyConflict(SavingsCommandError):
    status = 409


class SavingsIdempotencyInvalid(SavingsCommandError):
    status = 400


class SavingsIdempotencyUnknownOutcome(SavingsCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: SavingsIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: SavingsIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: SavingsIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one savings operation scope (SEPARATE_TXN claim +
    release-on-failure: every delegated command below is all-or-nothing, so
    a failed attempt is always burn-safe)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class SavingsOutcome:
    """Detached write result (safe to hold after commit / to replay)."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON, allow_nan=False).

    Deliberately excludes the FX-derived EUR values, so an exchange-rate
    change between retries keeps a retry a REPLAY instead of a conflict
    (identical rationale to budget_commands.request_hash).
    """
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> SavingsOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN."""
    # Decode semantics depend only on the ErrorMap, not the scope — any
    # operation engine decodes identically.
    decoded = _engine(CREATE_OPERATION).decode_stored(raw)
    return SavingsOutcome(changed=decoded.changed,
                          revision=decoded.revision,
                          affected_ids=decoded.affected_ids)


def _pre_validation_replay(user_id: int, key: str | None, req_hash: str,
                           operation: str) -> SavingsOutcome | None:
    """Replay/conflict decision BEFORE any validation (receipt ordering).
    An undecodable stored result maps to UNKNOWN OUTCOME, never a raw error."""
    if not key:
        return None
    raw = _engine(operation).lookup_committed(int(user_id), key, req_hash)
    if raw is not None:
        return _decode_stored(raw)
    return None


def _user_rates(user_id: int) -> dict:
    from db import get_settings
    return get_rates(get_settings(int(user_id)))


def _validate_currency(currency: str) -> str:
    code = str(currency or "").strip().upper()
    if code not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrency({
            "code": "UNSUPPORTED_CURRENCY",
            "message": f"Currency {code!r} is not supported.",
            "details": {"currency": code}})
    return code


def _q2(value) -> float:
    """Quantize to cents (half-up) — same semantics as commands._q2."""
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(str(float(value))).quantize(Decimal("0.01"),
                                                     rounding=ROUND_HALF_UP))


def _validate_goal_name(goal_name) -> str:
    name = str(goal_name or "").strip()
    if not name or len(name) > 120:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": "Goal name must be 1 to 120 characters."})
    return name


def _converted_eur(user_id: int, amount, currency: str, cap: float,
                   label: str) -> float:
    """Validate a positive finite amount and convert it to EUR with the
    user's rates (server-side FX truth, never a client-derived EUR value);
    enforce the (0, cap] EUR ceiling AFTER conversion."""
    try:
        value = float(amount)
    except (TypeError, ValueError) as exc:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": f"{label} must be numeric."}) from exc
    if not math.isfinite(value) or value <= 0:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": f"{label} must be > 0."})
    converted = to_eur(_q2(value), currency, _user_rates(user_id))
    if not math.isfinite(converted) or converted <= 0 or converted > cap:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": f"{label} must convert to within (0, {cap:,.0f}] EUR."})
    return converted


def _goal_name_taken(user_id: int, goal_name: str) -> bool:
    """Case-insensitive clash check over any LIVE goal row — mirrors
    db.rename_savings_goal's guard (db.py:2832-2845), which consults both
    Savings and SavingsAccount (a name occupied by a term account is just
    as taken)."""
    import sqlalchemy as sa
    from db import Savings, SavingsAccount, get_session
    with get_session() as s:
        clash = (s.query(Savings)
                 .filter(Savings.user_id == int(user_id),
                         Savings.is_deleted.is_not(True),
                         sa.func.lower(Savings.goal_name) == goal_name.lower())
                 .first())
        if clash is None:
            clash = (s.query(SavingsAccount)
                     .filter(SavingsAccount.user_id == int(user_id),
                             SavingsAccount.is_deleted.is_not(True),
                             sa.func.lower(SavingsAccount.goal_name)
                             == goal_name.lower())
                     .first())
        return clash is not None


def _goal_has_live_rows(user_id: int, goal_name: str) -> bool:
    """A goal 'exists' while it has live Savings rows or live term accounts."""
    import sqlalchemy as sa
    from db import Savings, SavingsAccount, get_session
    with get_session() as s:
        row = (s.query(Savings.id)
               .filter(Savings.user_id == int(user_id),
                       Savings.goal_name == goal_name,
                       Savings.is_deleted.is_not(True))
               .first())
        if row is not None:
            return True
        row = (s.query(SavingsAccount.id)
               .filter(SavingsAccount.user_id == int(user_id),
                       SavingsAccount.goal_name == goal_name,
                       SavingsAccount.is_deleted.is_not(True))
               .first())
        return row is not None


def _goal_target_and_rate(user_id: int, goal_name: str) -> tuple[float, float]:
    """The goal's current (target_eur, interest_rate) — the values the legacy
    dialogs stamp onto every new entry (app_pages/savings.py:112-114 / 527).
    Target parity anchor goal_attrs (savings.py:69-77): the LAST live row
    with target_eur > 0 — never a posted-interest credit row, which carries
    target_eur = 0.0 and would otherwise wipe the goal's target on the next
    carried-forward deposit/withdraw. The rate keeps the last positive
    deposit ordering: credit rows carry the earning rate forward. No live
    rows → (0.0, 0.0)."""
    from db import Savings, get_session
    with get_session() as s:
        target_row = (s.query(Savings.target_eur)
                      .filter(Savings.user_id == int(user_id),
                              Savings.goal_name == goal_name,
                              Savings.is_deleted.is_not(True),
                              Savings.target_eur > 0)
                      .order_by(Savings.date.desc(), Savings.created_at.desc())
                      .first())
        rate_row = (s.query(Savings.interest_rate)
                    .filter(Savings.user_id == int(user_id),
                            Savings.goal_name == goal_name,
                            Savings.is_deleted.is_not(True),
                            Savings.deposited_eur > 0)
                    .order_by(Savings.date.desc(), Savings.created_at.desc())
                    .first())
    target = float(target_row.target_eur) if target_row is not None else 0.0
    rate = float(rate_row.interest_rate or 0.0) if rate_row is not None else 0.0
    return target, rate


def _map_command_error(exc: Exception) -> SavingsCommandError:
    """FIN-04 CommandErrors → wire-ready typed rejections (exact messages)."""
    from services import commands
    if isinstance(exc, commands.InsufficientFunds):
        return InsufficientFundsRejected({
            "code": "INSUFFICIENT_FUNDS", "message": str(exc)})
    return SavingsRejected({
        "code": "MUTATION_REJECTED", "message": str(exc)})


def _outcome(result) -> SavingsOutcome:
    return SavingsOutcome(changed=bool(result.changed),
                          revision=(int(result.revision)
                                    if result.revision is not None else None),
                          affected_ids=tuple(str(rid)
                                             for rid in result.affected_ids))


def _store(operation: str, user_id: int, key: str | None, req_hash: str,
           outcome: SavingsOutcome) -> None:
    if key:
        _engine(operation).store_result(
            int(user_id), key, req_hash,
            {"changed": outcome.changed, "revision": outcome.revision,
             "affected_ids": list(outcome.affected_ids)})


def _release(operation: str, user_id: int, key: str | None) -> None:
    if key:
        _engine(operation).release_on_failure(int(user_id), key)


# ── Commands ──────────────────────────────────────────────────────────────────

def create_goal(user_id: int, *, goal_name: str, initial_amount: float,
                target_amount: float | None = None, currency: str = "EUR",
                interest_rate_pct: float = 0.0,
                initial_currency: str | None = None,
                initial_date: date | None = None,
                initial_notes: str = "",
                idempotency_key: str | None = None) -> SavingsOutcome:
    """Create a goal = FIRST DEPOSIT (legacy mechanism, savings.py:467-569):
    one deposit_to_goal row whose target_eur/interest_rate stamp the goal's
    configuration. Guards (NEW, mirroring rename's case-insensitive clash
    check): a live goal (or term account) with the same name
    case-insensitively → GOAL_NAME_TAKEN; unsupported currencies →
    UNSUPPORTED_CURRENCY; converted amounts (deposit and target) capped to
    (0, MAX_AMOUNT] EUR. The deposit itself can still hit the
    canonical unallocated-pool guard → INSUFFICIENT_FUNDS."""
    payload = {"goal_name": goal_name, "target_amount": target_amount,
               "currency": currency, "interest_rate_pct": interest_rate_pct,
               "initial_deposit": {"amount": initial_amount,
                                   "currency": initial_currency,
                                   "date": initial_date,
                                   "notes": initial_notes}}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      CREATE_OPERATION)
    if replayed is not None:
        return replayed

    from services import commands
    code = _validate_currency(currency)
    name = _validate_goal_name(goal_name)
    try:
        rate_pct = float(interest_rate_pct)
    except (TypeError, ValueError) as exc:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": "Interest rate must be numeric."}) from exc
    if not math.isfinite(rate_pct) or not 0.0 <= rate_pct <= 100.0:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": "Interest rate must be within 0..100 %."})
    dep_code = _validate_currency(initial_currency) \
        if initial_currency else code
    amount_eur = _converted_eur(user_id, initial_amount, dep_code,
                                MAX_DEPOSIT_EUR, "Deposit")
    target_eur = _converted_eur(user_id, target_amount, code,
                                MAX_GOAL_TARGET_EUR, "Target") \
        if target_amount is not None else 0.0
    if _goal_name_taken(user_id, name):
        raise GoalNameTaken({
            "code": "GOAL_NAME_TAKEN",
            "message": f"A goal named {name} already exists"})

    _marker, replay = _engine(CREATE_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        result = commands.deposit_to_goal(
            int(user_id), name, amount_eur, entry_date=initial_date,
            target_eur=target_eur, deposited=_q2(float(initial_amount)),
            currency=dep_code, interest_rate=rate_pct,
            notes=initial_notes or "")
    except commands.CommandError as exc:
        _release(CREATE_OPERATION, user_id, idempotency_key)
        raise _map_command_error(exc) from exc
    except Exception:
        _release(CREATE_OPERATION, user_id, idempotency_key)
        raise
    outcome = _outcome(result)
    _store(CREATE_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


def deposit(user_id: int, *, goal_name: str, amount: float,
            currency: str = "EUR", entry_date: date | None = None,
            notes: str = "", target_amount: float | None = None,
            idempotency_key: str | None = None) -> SavingsOutcome:
    """Deposit into a goal. goal_name MAY have no live rows — resurrecting
    an archived name is an intentional service-parity flow (the legacy goal
    picker offers non-live names; savings.py:468).

    The server converts the native amount (to_eur, user rates) and caps it
    to (0, MAX_AMOUNT] EUR, then delegates to deposit_to_goal with the
    consistent native triple. target_amount, when supplied, is an optional
    re-stamp (converted in the GOAL currency, capped to MAX_AMOUNT);
    when omitted the goal's current target is carried forward — the same
    value the legacy dialogs stamp (savings.py:112-114). Insufficient pool →
    INSUFFICIENT_FUNDS with the exact service message."""
    payload = {"goal_name": goal_name, "amount": amount, "currency": currency,
               "date": entry_date, "notes": notes,
               "target_amount": target_amount}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      DEPOSIT_OPERATION)
    if replayed is not None:
        return replayed

    from services import commands
    code = _validate_currency(currency)
    name = _validate_goal_name(goal_name)
    amount_eur = _converted_eur(user_id, amount, code, MAX_DEPOSIT_EUR,
                                "Deposit")
    if target_amount is not None:
        target_eur = _converted_eur(user_id, target_amount, code,
                                    MAX_GOAL_TARGET_EUR, "Target")
        _target, rate = _goal_target_and_rate(user_id, name)
    else:
        target_eur, rate = _goal_target_and_rate(user_id, name)

    _marker, replay = _engine(DEPOSIT_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        result = commands.deposit_to_goal(
            int(user_id), name, amount_eur, entry_date=entry_date,
            target_eur=target_eur, deposited=_q2(float(amount)),
            currency=code, interest_rate=rate, notes=notes or "")
    except commands.CommandError as exc:
        _release(DEPOSIT_OPERATION, user_id, idempotency_key)
        raise _map_command_error(exc) from exc
    except Exception:
        _release(DEPOSIT_OPERATION, user_id, idempotency_key)
        raise
    outcome = _outcome(result)
    _store(DEPOSIT_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


def withdraw(user_id: int, *, goal_name: str, amount: float,
             currency: str = "EUR", entry_date: date | None = None,
             notes: str = "",
             idempotency_key: str | None = None) -> SavingsOutcome:
    """Withdraw from a goal (negative deposit row). REQUIRED-B: passes
    deposited=-native_amount to withdraw_from_goal so the stored
    (deposited, currency, deposited_eur) triple is consistent for sync's
    derived-pair recompute (see module docstring) — the legacy caller keeps
    its byte-identical default. Overdraft (above posted principal) →
    INSUFFICIENT_FUNDS with the exact service message; the goal's current
    target is carried forward like the legacy dialogs do."""
    payload = {"goal_name": goal_name, "amount": amount, "currency": currency,
               "date": entry_date, "notes": notes}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      WITHDRAW_OPERATION)
    if replayed is not None:
        return replayed

    from services import commands
    code = _validate_currency(currency)
    name = _validate_goal_name(goal_name)
    amount_eur = _converted_eur(user_id, amount, code, MAX_DEPOSIT_EUR,
                                "Withdrawal")
    target_eur, _rate = _goal_target_and_rate(user_id, name)

    _marker, replay = _engine(WITHDRAW_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        result = commands.withdraw_from_goal(
            int(user_id), name, amount_eur, entry_date=entry_date,
            target_eur=target_eur, currency=code, notes=notes or "",
            deposited=-_q2(float(amount)))
    except commands.CommandError as exc:
        _release(WITHDRAW_OPERATION, user_id, idempotency_key)
        raise _map_command_error(exc) from exc
    except Exception:
        _release(WITHDRAW_OPERATION, user_id, idempotency_key)
        raise
    outcome = _outcome(result)
    _store(WITHDRAW_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


def rename_goal(user_id: int, *, old_name: str, new_name: str,
                idempotency_key: str | None = None) -> SavingsOutcome:
    """Rename a goal across its Savings rows AND its SavingsAccount linkage
    (db.rename_savings_goal, which already writes the RENAME audit). Unknown
    or fully-trashed old names → GOAL_NOT_FOUND; an unchanged name →
    MUTATION_REJECTED; db returning 0 (case-insensitive name clash) →
    GOAL_NAME_TAKEN. The shared data revision is bumped after the write
    (rename itself only audits).

    Crash-window safety: the rename commits inside db's OWN session (its
    transaction cannot take an in-session bump within this slice), so a
    failure AFTER the write (revision bump, result store) must NEVER release
    the claim — a same-key retry then replays as the pinned-safe 409
    IDEMPOTENCY_UNKNOWN_OUTCOME (the pre-validation lookup finds the
    result-less claim), never a re-run against moved state."""
    payload = {"old_name": old_name, "new_name": new_name}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      RENAME_OPERATION)
    if replayed is not None:
        return replayed

    import db as db_module
    old = _validate_goal_name(old_name)
    new = _validate_goal_name(new_name)
    if new == old:
        raise SavingsRejected({
            "code": "MUTATION_REJECTED",
            "message": "New goal name is unchanged."})
    if not _goal_has_live_rows(user_id, old):
        raise GoalNotFound({
            "code": "GOAL_NOT_FOUND",
            "message": f"Goal {old!r} not found."})

    _marker, replay = _engine(RENAME_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        renamed = int(db_module.rename_savings_goal(int(user_id), old, new))
        if not renamed:
            # taken (or clash-blocked) — pre-write, release is burn-safe
            _release(RENAME_OPERATION, user_id, idempotency_key)
            raise GoalNameTaken({
                "code": "GOAL_NAME_TAKEN",
                "message": f"A goal named {new} already exists"})
        revision = int(db_module.bump_data_revision(int(user_id)))
    except SavingsCommandError:
        raise
    except Exception:
        # Post-commit seam: the rename (and its audit) may already be
        # committed in db's own session, so releasing here would let a
        # same-key retry re-run against moved state. KEEP the claim: the
        # retry replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME.
        raise
    outcome = SavingsOutcome(changed=True, revision=revision, affected_ids=())
    _store(RENAME_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


def archive_goal(user_id: int, *, goal_name: str,
                 idempotency_key: str | None = None) -> SavingsOutcome:
    """Soft-delete a goal's rows (soft_delete_goal_checked parity): blocked
    while the goal still holds principal or active term accounts →
    GOAL_NOT_EMPTY with the exact service message; unknown or fully-trashed
    goals → GOAL_NOT_FOUND. The service bumps the shared revision itself."""
    payload = {"goal_name": goal_name}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      ARCHIVE_OPERATION)
    if replayed is not None:
        return replayed

    from services import commands
    name = _validate_goal_name(goal_name)
    if not _goal_has_live_rows(user_id, name):
        raise GoalNotFound({
            "code": "GOAL_NOT_FOUND",
            "message": f"Goal {name!r} not found."})

    _marker, replay = _engine(ARCHIVE_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        result = commands.archive_goal_checked(int(user_id), name)
    except commands.CommandError as exc:
        _release(ARCHIVE_OPERATION, user_id, idempotency_key)
        raise GoalNotEmpty({
            "code": "GOAL_NOT_EMPTY", "message": str(exc)}) from exc
    except Exception:
        _release(ARCHIVE_OPERATION, user_id, idempotency_key)
        raise
    outcome = _outcome(result)
    _store(ARCHIVE_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


def restore_row(user_id: int, savings_id: str,
                idempotency_key: str | None = None) -> SavingsOutcome:
    """Restore ONE trashed savings row (restore_savings_row_checked, pure
    parity): unknown ids are the service's changed=False no-op; system-leg
    rejections (the owning flow already booked the reversal) →
    MUTATION_REJECTED with the exact service message. Release-on-failure is
    burn-safe: the guard is deterministic, so a same-key retry gets the same
    rejection."""
    payload = {"savings_id": str(savings_id)}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      RESTORE_OPERATION)
    if replayed is not None:
        return replayed

    from services import commands
    _marker, replay = _engine(RESTORE_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        result = commands.restore_savings_row_checked(int(user_id),
                                                      str(savings_id))
    except commands.CommandError as exc:
        _release(RESTORE_OPERATION, user_id, idempotency_key)
        raise SavingsRejected({
            "code": "MUTATION_REJECTED", "message": str(exc)}) from exc
    except Exception:
        _release(RESTORE_OPERATION, user_id, idempotency_key)
        raise
    outcome = _outcome(result)
    _store(RESTORE_OPERATION, user_id, idempotency_key, req_hash, outcome)
    return outcome


# ── Reads ─────────────────────────────────────────────────────────────────────

def list_goals(user_id: int, limit: int = 100) -> dict:
    """User-scoped goal summary for the desktop Plan: goals sorted by name
    (capped), each with the LAST row's currency (the goal's native display
    currency), 2dp balances, 4dp progress, plus totals and the canonical
    unallocated pool. Read-only — no bump. Balances/rates come from
    get_savings_summary (POSTED principal semantics, FIN-04); the interest
    total counts POSTED interest credits only (rows with an accrual_key) —
    pending accrual is display-only and never surfaces as a posted total."""
    import pandas as pd

    from db import get_savings
    from services import finance_queries as finance
    summary = finance.get_savings_summary(int(user_id))
    frame = get_savings(int(user_id))
    currency_by_goal: dict[str, str] = {}
    if not frame.empty:
        ordered = frame.sort_values("date", kind="stable")
        for name, rows in ordered.groupby(
                ordered["goal_name"].fillna("")):
            last = rows.iloc[-1]
            currency_by_goal[str(name)] = str(last.get("currency") or "EUR")
    interest_total = 0.0
    if not frame.empty and "accrual_key" in frame.columns:
        credits = frame.loc[frame["accrual_key"].notna(), "deposited_eur"]
        interest_total = float(
            pd.to_numeric(credits, errors="coerce").fillna(0.0).sum())
    goals = []
    for goal in summary.get("goals", []):
        name = str(goal.get("goal_name") or "")
        balance = float(goal.get("balance_eur") or 0.0)
        target = float(goal.get("target_eur") or 0.0)
        goals.append({
            "goal_name": name,
            "balance_eur": round(balance, 2),
            "target_eur": target,
            "interest_rate_pct": float(goal.get("interest_rate_pct") or 0.0),
            "progress": round(balance / target, 4) if target > 0 else 0.0,
            "currency": currency_by_goal.get(name, "EUR"),
        })
    goals.sort(key=lambda item: item["goal_name"])
    return {
        "goals": goals[:max(1, int(limit))],
        "total_balance_eur": round(float(summary.get("total_balance_eur")
                                         or 0.0), 2),
        "interest_total_eur": round(interest_total, 2),
        "unallocated_eur": round(float(finance.unallocated_funds_eur(int(user_id))), 2),
    }
