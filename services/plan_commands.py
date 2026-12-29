"""services/plan_commands.py — one-transaction runner for the Plan actions
on recurring templates, loans and planned purchases (NJO-13).

Every command runs in ONE transaction: idempotency claim, revision check,
write, audit entry, data-revision bump and stored result. So a retry with the
same key replays, a rejection leaves nothing behind (the key included), and
nobody can change the row between the check and the write.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from domain.money import SUPPORTED_CURRENCIES, get_rates, to_eur
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  store_result_on_marker)


class PlanCommandError(Exception):
    """A rejected Plan action: HTTP status plus the wire-ready detail."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.detail = {"code": code, "message": message}


@dataclass(frozen=True)
class PlanOutcome:
    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    message: str


def rejected(message: str) -> PlanCommandError:
    return PlanCommandError(422, "MUTATION_REJECTED", message)


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: PlanCommandError(
        409, "IDEMPOTENCY_KEY_REUSED",
        "Idempotency key reused with a different payload"),
    on_invalid=lambda exc: PlanCommandError(
        400, "IDEMPOTENCY_KEY_INVALID", str(exc)),
    on_unknown=lambda exc: PlanCommandError(
        409, "IDEMPOTENCY_UNKNOWN_OUTCOME",
        "The outcome of a previous attempt with this Idempotency-Key is "
        "unknown — check the list, then retry with a NEW key."),
)


def run_plan_command(user_id: int, operation: str, payload: dict,
                     idempotency_key: str | None, *,
                     prepare: Callable[[], object],
                     execute: Callable[[object, object],
                                       tuple[bool, tuple, str]]) -> PlanOutcome:
    """Run ``execute(session, prepared) -> (changed, affected_ids, message)``.

    ``prepare`` runs before the transaction. Use it for reads that open their
    own session (taxonomy, rates), because the taxonomy read can write and
    would wait for this transaction's lock. ``payload`` holds only what the
    client sent, so a retry replays even if the rates or the row moved."""
    import db as db_module
    from services.commands import (CommandError, ConfirmationRequired,
                                   InsufficientFunds, LoanNotFound)

    engine = IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.CALLER_TXN,
        release_policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN,
        hash_allow_nan=False)

    def replay(raw: dict) -> PlanOutcome:
        base = engine.decode_stored(raw)
        return PlanOutcome(base.changed, base.revision, base.affected_ids,
                           str(raw.get("message") or ""))

    payload_hash = engine.request_hash(payload)
    if idempotency_key:
        stored = engine.lookup_committed(int(user_id), idempotency_key,
                                         payload_hash)
        if stored is not None:
            return replay(stored)
    prepared = prepare()
    try:
        with db_module.get_session() as session:
            marker, stored = engine.claim_on_session(
                session, int(user_id), idempotency_key, payload_hash)
            if stored is not None:
                return replay(stored)
            # The bump comes first because it takes the write lock.
            revision = db_module.bump_data_revision(int(user_id),
                                                    session=session)
            changed, affected, message = execute(session, prepared)
            outcome = PlanOutcome(changed, revision if changed else None,
                                  tuple(affected), message)
            store_result_on_marker(marker, {
                "changed": outcome.changed, "revision": outcome.revision,
                "affected_ids": list(outcome.affected_ids),
                "message": outcome.message})
    except LoanNotFound as exc:
        raise PlanCommandError(404, "LOAN_NOT_FOUND", "Loan not found.") from exc
    except InsufficientFunds as exc:
        raise PlanCommandError(422, "INSUFFICIENT_FUNDS", str(exc)) from exc
    except ConfirmationRequired as exc:
        raise PlanCommandError(422, "CONFIRMATION_REQUIRED", str(exc)) from exc
    except CommandError as exc:
        raise rejected(str(exc)) from exc
    return outcome


def row_revision(row, related=None) -> str:
    """Digest of one ORM row (and of ``related`` data, if given). A write to
    another row does not make this one stale."""
    fields = {column.name: getattr(row, column.name)
              for column in row.__table__.columns
              if column.name not in ("created_at", "updated_at")}
    return canonical_request_hash({"row": fields, "related": related})


def require_revision(if_match: str | None, area: str = "PLAN") -> None:
    if if_match is None:
        raise PlanCommandError(428, f"{area}_REVISION_REQUIRED",
                               "If-Match revision is required")


def check_revision(if_match: str | None, current: str,
                   area: str = "PLAN") -> None:
    require_revision(if_match, area)
    if if_match.strip().strip('"') != current:
        raise PlanCommandError(
            409, f"{area}_REVISION_CONFLICT",
            "This was changed elsewhere, so nothing was saved. Check the "
            "current values and try again.")


def revision_guard(if_match: str | None,
                   current: Callable[[object], str | None]
                   ) -> Callable[[object], None]:
    """A ``check(session)`` for commands that own their transaction. Call it
    first in the transaction: it takes the write lock, so nobody can change
    the data between the check and the write. ``current(session)`` returns
    None when the data does not exist; the command itself answers that."""
    def check(session) -> None:
        connection = session.connection()
        if (connection.dialect.name == "sqlite"
                and not connection.connection.driver_connection.in_transaction):
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        revision = current(session)
        if revision is not None:
            check_revision(if_match, revision)
    return check


def user_rates(user_id: int) -> dict:
    from db import get_settings
    return get_rates(get_settings(int(user_id)))


def converted_eur(amount: float, currency: str, rates: dict, cap: float) -> float:
    """Convert a positive amount with the user's own rates, within (0, cap]."""
    if currency not in SUPPORTED_CURRENCIES:
        raise PlanCommandError(422, "UNSUPPORTED_CURRENCY",
                               f"Currency {currency!r} is not supported.")
    eur = to_eur(amount, currency, rates)
    if not math.isfinite(eur) or not 0 < eur <= cap:
        raise rejected(f"The amount must convert to within (0, {cap:,.0f}] EUR.")
    return eur


def check_category(taxonomy: dict, category: str, subcategory: str = "",
                   current: tuple[str, str] | None = None) -> None:
    """Reject a category outside the user's taxonomy. ``current`` is the pair
    that the row has now: it stays valid even if the user removed it later."""
    if (category, subcategory) == current:
        return
    if category not in taxonomy:
        raise rejected(f"Category {category!r} does not exist.")
    if subcategory and subcategory not in taxonomy[category]:
        raise rejected(f"Subcategory {subcategory!r} is not part of "
                       f"{category!r}.")
