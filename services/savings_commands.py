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
before writing and rolls back on failure — so a PRE-commit failed attempt
gives the key back burn-safely; since 5E-0b the engine latches the
POST-COMMIT phase — the delegate's write commit, or execute's successful
return — and a failure past that latch NEVER releases: the same-key retry
replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME instead of re-moving money,
backlog #43).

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
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)
from services.plan_commands import (PlanCommandError, require_revision, revision_guard,
                                    row_revision)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring budget_commands' three scopes).
CREATE_OPERATION = "plan.savings_create"
RENAME_OPERATION = "plan.savings_rename"
ARCHIVE_OPERATION = "plan.savings_archive"
DEPOSIT_OPERATION = "plan.savings_deposit"
WITHDRAW_OPERATION = "plan.savings_withdraw"
RESTORE_OPERATION = "plan.savings_restore"
# Wave 5E-1 (terms & interest) — five mutating + one read-only surface.
TERM_OPEN_OPERATION = "plan.savings_term_open"
TERM_SETTLE_OPERATION = "plan.savings_term_settle"
TERM_ARCHIVE_OPERATION = "plan.savings_term_archive"
TERM_RESTORE_OPERATION = "savings_term_restore"
INTEREST_POST_OPERATION = "plan.savings_interest_post"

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
    a failed attempt is always burn-safe — PRE-commit failures release;
    POST-commit failures keep the claim per the engine's 5E-0b latch)."""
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
    if abs(float(value)) >= 1e15:  # too large for cents; the caps reject it
        return float(value)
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


def _outcome_and_cache(result) -> tuple[SavingsOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    outcome = _outcome(result)
    return outcome, {"changed": outcome.changed, "revision": outcome.revision,
                     "affected_ids": list(outcome.affected_ids)}


def _goal_guard(user_id: int, goal_name: str, if_match: str | None):
    """revision_guard for the live entries of one goal."""
    from services.savings_edit_commands import _live_rows, goal_revision
    return revision_guard(if_match, lambda session: goal_revision(
        _live_rows(session, user_id, goal_name)))


def _row_guard(model, user_id: int, row_id: str, if_match: str | None):
    """revision_guard for one savings entry or term account."""
    def current(session):
        row = session.query(model).filter_by(
            id=str(row_id), user_id=int(user_id)).first()
        return row and row_revision(row)
    return revision_guard(if_match, current)


def _release(operation: str, user_id: int, key: str | None) -> None:
    if key:
        _engine(operation).release_on_failure(int(user_id), key)


def _map_or_none(exc: Exception) -> Exception | None:
    """FIN-04 CommandErrors → wire-ready typed rejections (exact messages);
    anything else re-raises raw (the scaffold's release still applies)."""
    from services import commands
    if isinstance(exc, commands.CommandError):
        return _map_command_error(exc)
    return None


def _archive_or_none(exc: Exception) -> Exception | None:
    """archive_goal_checked CommandError → GOAL_NOT_EMPTY (exact message)."""
    from services import commands
    if isinstance(exc, commands.CommandError):
        return GoalNotEmpty({
            "code": "GOAL_NOT_EMPTY", "message": str(exc)})
    return None


def _restore_or_none(exc: Exception) -> Exception | None:
    """restore_savings_row_checked CommandError → MUTATION_REJECTED."""
    from services import commands
    if isinstance(exc, commands.ConfirmationRequired):
        return SavingsRejected({
            "code": "CONFIRMATION_REQUIRED", "message": str(exc)})
    if isinstance(exc, commands.CommandError):
        return SavingsRejected({
            "code": "MUTATION_REJECTED", "message": str(exc)})
    return None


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

    def _validate():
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
        return name, amount_eur, target_eur, dep_code, rate_pct

    def _execute(validated):
        from services import commands
        name, amount_eur, target_eur, dep_code, rate_pct = validated
        return commands.deposit_to_goal(
            int(user_id), name, amount_eur, entry_date=initial_date,
            target_eur=target_eur, deposited=_q2(float(initial_amount)),
            currency=dep_code, interest_rate=rate_pct,
            notes=initial_notes or "")

    return run_idempotent(
        _engine(CREATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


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

    def _validate():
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
        return code, name, amount_eur, target_eur, rate

    def _execute(validated):
        from services import commands
        code, name, amount_eur, target_eur, rate = validated
        return commands.deposit_to_goal(
            int(user_id), name, amount_eur, entry_date=entry_date,
            target_eur=target_eur, deposited=_q2(float(amount)),
            currency=code, interest_rate=rate, notes=notes or "")

    return run_idempotent(
        _engine(DEPOSIT_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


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

    def _validate():
        code = _validate_currency(currency)
        name = _validate_goal_name(goal_name)
        amount_eur = _converted_eur(user_id, amount, code, MAX_DEPOSIT_EUR,
                                    "Withdrawal")
        target_eur, _rate = _goal_target_and_rate(user_id, name)
        return code, name, amount_eur, target_eur

    def _execute(validated):
        from services import commands
        code, name, amount_eur, target_eur = validated
        return commands.withdraw_from_goal(
            int(user_id), name, amount_eur, entry_date=entry_date,
            target_eur=target_eur, currency=code, notes=notes or "",
            deposited=-_q2(float(amount)))

    return run_idempotent(
        _engine(WITHDRAW_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


def rename_goal(user_id: int, *, old_name: str, new_name: str,
                if_match: str | None,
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

    def _validate():
        require_revision(if_match)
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
        return old, new

    def _execute(validated):
        import db as db_module
        old, new = validated
        try:
            renamed = int(db_module.rename_savings_goal(
                int(user_id), old, new,
                check=_goal_guard(user_id, old, if_match)))
        except PlanCommandError:
            # The revision check failed — pre-write, release is burn-safe
            _release(RENAME_OPERATION, user_id, idempotency_key)
            raise
        if not renamed:
            # taken (or clash-blocked) — pre-write, release is burn-safe
            _release(RENAME_OPERATION, user_id, idempotency_key)
            raise GoalNameTaken({
                "code": "GOAL_NAME_TAKEN",
                "message": f"A goal named {new} already exists"})
        return int(db_module.bump_data_revision(int(user_id)))

    # release_on_error=False is the 5D rework fix, preserved: the rename
    # commits inside db's OWN session, so a failure AFTER the write (bump,
    # store) must NEVER release — the same-key retry replays as the
    # pinned-safe 409 IDEMPOTENCY_UNKNOWN_OUTCOME instead of re-running
    # against moved state. The pre-write taken-release stays INSIDE
    # execute, before the raise.
    return run_idempotent(
        _engine(RENAME_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=lambda revision: (
            SavingsOutcome(changed=True, revision=revision, affected_ids=()),
            {"changed": True, "revision": revision, "affected_ids": []}),
        decode=_decode_stored,
        release_on_error=False,
    )


def archive_goal(user_id: int, *, goal_name: str, if_match: str | None,
                 idempotency_key: str | None = None) -> SavingsOutcome:
    """Soft-delete a goal's rows (soft_delete_goal_checked parity): blocked
    while the goal still holds principal or active term accounts →
    GOAL_NOT_EMPTY with the exact service message; unknown or fully-trashed
    goals → GOAL_NOT_FOUND. The service bumps the shared revision itself."""
    payload = {"goal_name": goal_name}

    def _validate():
        require_revision(if_match)
        name = _validate_goal_name(goal_name)
        if not _goal_has_live_rows(user_id, name):
            raise GoalNotFound({
                "code": "GOAL_NOT_FOUND",
                "message": f"Goal {name!r} not found."})
        return name

    def _execute(name):
        from services import commands
        return commands.archive_goal_checked(
            int(user_id), name, check=_goal_guard(user_id, name, if_match))

    return run_idempotent(
        _engine(ARCHIVE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_archive_or_none,
    )


def restore_row(user_id: int, savings_id: str,
                idempotency_key: str | None = None, *,
                if_match: str | None,
                confirmed: bool = False) -> SavingsOutcome:
    """Restore ONE trashed savings row (restore_savings_row_checked, pure
    parity): unknown ids are the service's changed=False no-op; system-leg
    rejections (the owning flow already booked the reversal) →
    MUTATION_REJECTED with the exact service message. Release-on-failure is
    burn-safe: the guard is deterministic, so a same-key retry gets the same
    rejection."""
    payload = {"savings_id": str(savings_id)}
    if confirmed:
        payload["confirmed"] = True

    def _execute(_validated):
        from db import Savings
        from services import commands
        return commands.restore_savings_row_checked(
            int(user_id), str(savings_id), confirmed=confirmed,
            check=_row_guard(Savings, user_id, savings_id, if_match))

    return run_idempotent(
        _engine(RESTORE_OPERATION), int(user_id), payload, idempotency_key,
        validate=lambda: require_revision(if_match),
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_restore_or_none,
    )


# ── Wave 5E-1: term deposits & monthly interest ───────────────────────────────
#
# All five mutating wrappers take run_idempotent's DEFAULT
# release_on_error=True: every deterministic rejection below raises
# in-session PRE-commit (open's InsufficientFunds validates the goal
# principal before any write; the archive/restore guards raise before their
# first flush), so a failed attempt releases the claim burn-safely and a
# same-key retry re-executes into the SAME rejection. The 5E-0b
# _PostCommitGuard latches every write-carrying commit the delegates make
# (they all bump AFTER commit), so a POST-commit failure keeps the claim and
# the retry replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME — an engine
# invariant, not a wrapper obligation (decision (d); rename's
# release_on_error=False shape is deliberately NOT copied).

def _term_snapshot(user_id: int, account_id: str):
    """Detached live read of ONE term account (None when unknown/trashed)."""
    from db import SavingsAccount, get_session
    with get_session() as s:
        acc = s.query(SavingsAccount).filter(
            SavingsAccount.id == str(account_id),
            SavingsAccount.user_id == int(user_id),
            SavingsAccount.is_deleted.is_not(True)).first()
        if acc is None:
            return None
        return {
            "id": str(acc.id),
            "goal_name": str(acc.goal_name or ""),
            "name": str(acc.name or ""),
            "amount": float(acc.amount if acc.amount is not None
                            else acc.amount_eur or 0.0),
            "currency": str(acc.currency or "EUR"),
            "amount_eur": float(acc.amount_eur or 0.0),
            "annual_rate": float(acc.annual_rate or 0.0),
            "early_annual_rate": (None if acc.early_annual_rate is None
                                  else float(acc.early_annual_rate)),
            "start_date": acc.start_date,
            "maturity_date": acc.maturity_date,
            "status": str(acc.status or "active"),
        }


def open_term(user_id: int, *, goal_name: str, name: str, amount: float,
              currency: str = "EUR", annual_rate_pct: float = 0.0,
              start_date: date | None = None,
              maturity_date: date | None = None, notes: str = "",
              idempotency_key: str | None = None) -> SavingsOutcome:
    """Open a fixed-term deposit funded FROM a goal — zero-sum in one
    transaction (commands.open_term_from_goal). Coordinator decision (a): an
    unknown goal is GOAL_NOT_FOUND (mirroring rename/archive);
    INSUFFICIENT_FUNDS — with the exact FIN-04 message — is reserved for a
    KNOWN goal whose posted principal is too small (it raises in-session
    pre-commit, so a keyed failed attempt releases and retries into the same
    422). Decision (b): NO early_annual_rate on this surface — legacy leaves
    it NULL; an early withdrawal pays principal only unless a rate was
    agreed out-of-band (settle still honors a stored one).

    REQUIRED-B sync fix #1 (backlog #38): the goal debit stores the
    CONSISTENT native triple (deposited=-q2(native)) via open_term_from_goal's
    optional ``deposited`` param — the legacy caller keeps its byte-identical
    default. The debit's target/rate stay 0.0 exactly as the legacy dialog
    writes them (open_term_from_goal defaults)."""
    payload = {"goal_name": goal_name, "name": name, "amount": amount,
               "currency": currency, "annual_rate_pct": annual_rate_pct,
               "start_date": start_date, "maturity_date": maturity_date,
               "notes": notes}

    def _validate():
        code = _validate_currency(currency)
        goal = _validate_goal_name(goal_name)
        native = _q2(float(amount))
        amount_eur = _converted_eur(user_id, amount, code, MAX_DEPOSIT_EUR,
                                    "Term amount")
        if not _goal_has_live_rows(user_id, goal):
            raise GoalNotFound({
                "code": "GOAL_NOT_FOUND",
                "message": f"Goal {goal!r} not found."})
        # name/dates/rate guards keep the DELEGATE's exact messages
        # ("The term account needs a name." / "Maturity date must be after
        # the start date." / "Annual rate must be between 0 and 100.") —
        # all deterministic pre-commit rejections.
        return code, goal, amount_eur, native

    def _execute(validated):
        from services import commands
        code, goal, amount_eur, native = validated
        return commands.open_term_from_goal(
            int(user_id), goal, str(name), amount_eur,
            float(annual_rate_pct), start_date, maturity_date,
            currency=code, amount=native, deposited=-native,
            notes=notes or "")

    return run_idempotent(
        _engine(TERM_OPEN_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


def _term_trashed(user_id: int, account_id: str) -> bool:
    """True when the id belongs to a soft-deleted (trashed) term account —
    _term_snapshot conflates unknown and trashed (its live read is None for
    both), but only the trashed shape can reach a write path (backlog #48)."""
    from db import SavingsAccount, get_session
    with get_session() as s:
        acc = s.query(SavingsAccount.id).filter(
            SavingsAccount.id == str(account_id),
            SavingsAccount.user_id == int(user_id),
            SavingsAccount.is_deleted.is_(True)).first()
        return acc is not None


def settle_term(user_id: int, account_id: str,
                idempotency_key: str | None = None, *,
                if_match: str | None) -> SavingsOutcome:
    """Settle (withdraw) a term deposit into its goal — principal + realized
    interest, exactly once, in one transaction. The payout mirrors the
    legacy dialog (app_pages/savings.py:283-294): matured pays the full term
    value (monthly compounding, payout dated at maturity); early pays the
    agreed early rate (simple ACT/365) when one exists, principal only
    otherwise (decision (b)); accounts without dates are principal only.
    Unknown or already-settled accounts are the delegate's changed=False
    no-op (replay/no-op parity — never a double credit). A TRASHED account
    is the same benign no-op without delegating (backlog #48): the delegate
    ignores is_deleted and would close the trashed account with a
    principal-only credit in the legacy inconsistent triple.

    REQUIRED-B sync fix #2 (backlog #38): the principal credit stores the
    CONSISTENT native triple (deposited=+q2(native), the account's currency)
    via settle_term_account's optional ``deposited`` param."""
    payload = {"account_id": str(account_id)}

    def _execute(_validated):
        from datetime import date as _date

        from db import SavingsAccount
        from finance import calculate_term_payout
        from services import commands
        # The check also covers the snapshot below: a term that changes after
        # it was read has another revision.
        check = _row_guard(SavingsAccount, user_id, account_id, if_match)
        snapshot = _term_snapshot(user_id, account_id)
        if snapshot is None:
            if _term_trashed(user_id, account_id):
                # Backlog #48: never settle a trashed account — restore it
                # first. Benign no-op parity with the unknown-id path
                # (changed=False, nothing written, no revision bump).
                return SavingsOutcome(changed=False, revision=None,
                                      affected_ids=())
            return commands.settle_term_account(
                int(user_id), str(account_id), realized_interest_eur=0.0,
                check=check)
        today = _date.today()
        start = snapshot["start_date"]
        maturity = snapshot["maturity_date"]
        has_dates = start is not None and maturity is not None
        matured = has_dates and maturity <= today
        payout_date = maturity if matured else today
        payout = calculate_term_payout(
            snapshot["amount_eur"], snapshot["annual_rate"],
            start if has_dates else None, payout_date,
            maturity_date=maturity if has_dates else None,
            early_annual_rate_pct=snapshot["early_annual_rate"],
            withdrawal_kind=("matured" if matured
                             else ("early" if has_dates else "no_dates")))
        return commands.settle_term_account(
            int(user_id), str(account_id),
            realized_interest_eur=payout["interest_eur"],
            payout_date=payout_date,
            deposited=_q2(snapshot["amount"]), check=check)

    return run_idempotent(
        _engine(TERM_SETTLE_OPERATION), int(user_id), payload, idempotency_key,
        validate=lambda: require_revision(if_match),
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


def archive_term(user_id: int, account_id: str,
                 idempotency_key: str | None = None, *,
                 if_match: str | None) -> SavingsOutcome:
    """Soft-delete a term account (commands.soft_delete_account_checked,
    exact guard message): an ACTIVE account holding value must be settled
    first — deleting it would lose track of the money. Unknown ids are the
    delegate's changed=False no-op."""
    payload = {"account_id": str(account_id)}

    def _execute(_validated):
        from db import SavingsAccount
        from services import commands
        return commands.soft_delete_account_checked(
            int(user_id), str(account_id),
            check=_row_guard(SavingsAccount, user_id, account_id, if_match))

    return run_idempotent(
        _engine(TERM_ARCHIVE_OPERATION), int(user_id), payload,
        idempotency_key,
        validate=lambda: require_revision(if_match),
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


def restore_term(user_id: int, account_id: str,
                 idempotency_key: str | None = None, *,
                 if_match: str | None) -> SavingsOutcome:
    """Restore ONE trashed term account (commands.restore_savings_account_
    checked, exact guard messages): refuses when the linked goal no longer
    exists (the money would be orphaned) and when an ACTIVE account with
    value sits in the trash (restoring would re-lock money its goal already
    released). Unknown / not-trashed ids are changed=False no-ops."""
    payload = {"account_id": str(account_id)}

    def _execute(_validated):
        from db import SavingsAccount
        from services import commands
        return commands.restore_savings_account_checked(
            int(user_id), str(account_id),
            check=_row_guard(SavingsAccount, user_id, account_id, if_match))

    return run_idempotent(
        _engine(TERM_RESTORE_OPERATION), int(user_id), payload,
        idempotency_key,
        validate=lambda: require_revision(if_match),
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


def post_interest(user_id: int, *, asof: date | None = None,
                  idempotency_key: str | None = None) -> SavingsOutcome:
    """Post accrued savings interest for every goal up to ``asof``
    (commands.post_monthly_interest; default = end of the previous month,
    resolved INSIDE the delegate). A future ``asof`` is rejected BEFORE the
    claim (backlog #47): posting past today would book unearned accrual as
    realized income. Idempotent per goal via the user-scoped accrual marker
    (unique index): same-month reruns are changed=False no-ops, and an
    out-of-order EARLIER `asof` after a later-dated posting is a no-op too
    (the delegate subtracts every marker row regardless of date — a dated
    filter let each distinct past month re-book accrual). Runs keylessly
    unless a key is supplied; the hashed
    payload carries only the CLIENT-supplied asof (None = the default)."""
    payload = {"asof": asof}

    def _validate():
        # Deterministic pre-claim rejection (validate runs before the claim,
        # so a rejected attempt claims nothing and releases nothing).
        if asof is not None and asof > date.today():
            raise SavingsRejected({
                "code": "MUTATION_REJECTED",
                "message": "Interest cannot be posted for a future date."})
        return asof

    def _execute(_validated):
        from services import commands
        return commands.post_monthly_interest(int(user_id), asof=asof)

    return run_idempotent(
        _engine(INTEREST_POST_OPERATION), int(user_id), payload,
        idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_or_none,
    )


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

    from db import Savings, get_savings, get_session
    from services import finance_queries as finance
    from services.savings_edit_commands import goal_revision
    summary = finance.get_savings_summary(int(user_id))
    frame = get_savings(int(user_id))
    currency_by_goal: dict[str, str] = {}
    revision_by_goal: dict[str, str] = {}
    if not frame.empty:
        ordered = frame.sort_values("date", kind="stable", na_position="first")
        for name, rows in ordered.groupby(
                ordered["goal_name"].fillna("")):
            last = rows.iloc[-1]
            currency_by_goal[str(name)] = str(last.get("currency") or "EUR")
        with get_session() as s:
            live: dict[str, list] = {}
            for row in s.query(Savings).filter(
                    Savings.user_id == int(user_id),
                    Savings.is_deleted.is_not(True)):
                live.setdefault(str(row.goal_name or ""), []).append(row)
            revision_by_goal = {name: goal_revision(rows)
                                for name, rows in live.items()}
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
            "revision": revision_by_goal[name],
        })
    goals.sort(key=lambda item: item["goal_name"])
    return {
        "goals": goals[:max(1, int(limit))],
        "total_balance_eur": round(float(summary.get("total_balance_eur")
                                         or 0.0), 2),
        "interest_total_eur": round(interest_total, 2),
        "unallocated_eur": round(float(finance.unallocated_funds_eur(int(user_id))), 2),
    }


def list_terms(user_id: int, limit: int = 100) -> dict:
    """User-scoped term-account list for the desktop Plan — read-only, no
    bump. Value math mirrors the legacy term card (app_pages/savings.py:
    637-651) and the locked KPI (services/finance_queries.py:471-484):
    current value compounds monthly up to min(maturity, today), maturity
    value projects to maturity, no-date accounts count at principal with no
    accrual, and ``locked_eur`` is exactly finance_queries.get_locked_savings
    (open accounts only — settled/trashed never lock). Ordering parity:
    db.get_savings_accounts (maturity ASC nullslast, created_at ASC)."""
    import pandas as pd

    from finance import accrued_value, maturity_value
    from db import SavingsAccount, get_savings_accounts, get_session
    from services import finance_queries as finance
    from services.plan_commands import row_revision
    today = date.today()
    frame = get_savings_accounts(int(user_id))
    with get_session() as s:
        revisions = {str(term.id): row_revision(term) for term in
                     s.query(SavingsAccount).filter(
                         SavingsAccount.user_id == int(user_id))}
    terms: list[dict] = []
    if frame is not None and not frame.empty:
        for _, row in frame.head(max(1, int(limit))).iterrows():
            start = (row["start_date"].date()
                     if pd.notna(row["start_date"]) else None)
            maturity = (row["maturity_date"].date()
                        if pd.notna(row["maturity_date"]) else None)
            has_dates = start is not None and maturity is not None
            amount_eur = float(row["amount_eur"] or 0.0)
            rate = float(row["annual_rate"] or 0.0)
            status = str(row["status"] or "active")
            if has_dates:
                end = maturity if maturity < today else today
                current_value = accrued_value(amount_eur, rate, start, end)
                maturity_value_eur = maturity_value(amount_eur, rate,
                                                    start, maturity)
                days_left = (maturity - today).days
            else:
                current_value = amount_eur
                maturity_value_eur = amount_eur
                days_left = None
            terms.append({
                "id": str(row["id"]),
                "goal_name": str(row["goal_name"] or ""),
                "name": str(row["name"] or ""),
                "amount": float(row["amount"] or 0.0),
                "amount_eur": round(amount_eur, 2),
                "currency": str(row["currency"] or "EUR"),
                "annual_rate": rate,
                "early_annual_rate": (None if pd.isna(row["early_annual_rate"])
                                      else float(row["early_annual_rate"])),
                "current_value_eur": round(float(current_value), 2),
                "maturity_value_eur": round(float(maturity_value_eur), 2),
                "days_left": days_left,
                "matured": bool(status == "active" and has_dates
                                and maturity <= today),
                "status": status,
                "start_date": start,
                "maturity_date": maturity,
                "revision": revisions[str(row["id"])],
            })
    return {
        "terms": terms,
        "locked_eur": round(float(finance.get_locked_savings(int(user_id))), 2),
        "count": len(terms),
    }
