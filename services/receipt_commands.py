"""services/receipt_commands.py — idempotent receipt line-item saves.

Service-owned wrapper around the atomic bulk save in services.commands
(save_receipt_items). This module owns the ENTIRE durable idempotency
lifecycle for receipt review — pre-validation replay/conflict check,
claim via the shared mutation_idempotency machinery (db._claim_idempotency),
result caching, and release on failure — so the HTTP layer never touches
sessions, ORM rows, or db internals (service-owned-writes law).

Failure semantics:

* key reuse with a different payload → ReceiptIdempotencyConflict (409
  IDEMPOTENCY_KEY_REUSED), before any validation runs;
* a stored result that fails to decode/validate (crash between claim and
  save, concurrent same-key loser, undecodable cache entry) is an UNKNOWN
  outcome → ReceiptIdempotencyUnknownOutcome (409
  IDEMPOTENCY_UNKNOWN_OUTCOME): never a silent success, never a raw 500;
  the claim is kept so the same key keeps failing until the ledger is
  verified — the client must retry with a NEW key;
* ANY failure of the save itself releases the claim (save_receipt_items is
  one transaction covering rows, audit AND the revision bump: a failure
  means nothing was written, so the key is safe to burn) and re-raises —
  CommandError is mapped to ReceiptItemsRejected (422 MUTATION_REJECTED),
  unexpected exceptions propagate unchanged.

Since 5D-0 the claim/replay/store/release MECHANICS live in the shared
services/idempotency.py engine; this module keeps the receipts wire
contract (operation scope, payload-hash composition, typed errors, decode
semantics) and the policy choices (SEPARATE_TXN claim, release-on-failure).
"""

from __future__ import annotations

from dataclasses import dataclass

from services import commands
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, run_idempotent)

# Shared operation scope inside mutation_idempotency (mirrors 5A-1 import
# saves being a distinct operation from expense CRUD).
OPERATION = "activity.receipt_items"

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your expenses ledger, then retry with a "
               "NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class ReceiptSaveRejected(Exception):
    """A receipt save/idempotency rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "receipt save rejected")
        self.detail = dict(detail)


class ReceiptIdempotencyConflict(ReceiptSaveRejected):
    status = 409


class ReceiptIdempotencyInvalid(ReceiptSaveRejected):
    status = 400


class ReceiptIdempotencyUnknownOutcome(ReceiptSaveRejected):
    status = 409


class ReceiptItemsRejected(ReceiptSaveRejected):
    status = 422


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: ReceiptIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: ReceiptIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: ReceiptIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


_ENGINE = IdempotencyEngine(
    operation=OPERATION, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
    release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
    session_factory=_session_factory)


@dataclass(frozen=True)
class ReceiptSaveOutcome:
    """Detached save result (safe to hold after commit / to replay)."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]


def request_hash(items_payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON).

    Deliberately excludes the FX-derived amount_eur, so an exchange-rate
    change between retries keeps a retry a REPLAY instead of a conflict.
    """
    return _ENGINE.request_hash(items_payload)


def _decode_stored(raw) -> ReceiptSaveOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN."""
    decoded = _ENGINE.decode_stored(raw)
    return ReceiptSaveOutcome(changed=decoded.changed,
                              revision=decoded.revision,
                              affected_ids=decoded.affected_ids)


def _pre_validation_replay(user_id: int, key: str, req_hash: str
                           ) -> ReceiptSaveOutcome | None:
    """Replay/conflict decision BEFORE any validation (same ordering as the
    expense commands). Uses db's public lookup; an undecodable stored result
    maps to UNKNOWN OUTCOME, never a raw error."""
    raw = _ENGINE.lookup_committed(int(user_id), key, req_hash)
    if raw is not None:
        return _decode_stored(raw)
    return None


def _outcome_and_cache(result) -> tuple[ReceiptSaveOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    outcome = ReceiptSaveOutcome(
        changed=bool(result.changed), revision=result.revision,
        affected_ids=tuple(str(value) for value in result.affected_ids))
    return outcome, {"changed": outcome.changed, "revision": outcome.revision,
                     "affected_ids": list(outcome.affected_ids)}


def _map_save_error(exc: Exception) -> Exception | None:
    """save_receipt_items CommandError → ReceiptItemsRejected (422
    MUTATION_REJECTED); anything else re-raises raw (release still applies)."""
    if isinstance(exc, commands.CommandError):
        return ReceiptItemsRejected({
            "code": "MUTATION_REJECTED", "message": str(exc)})
    return None


def pre_validation_replay(user_id: int, items_payload: dict,
                          idempotency_key: str | None) -> ReceiptSaveOutcome | None:
    """Public replay/conflict decision for HTTP layers: MUST run before any
    payload validation, so a committed retry replays (even if today's FX or
    live validation state moved on) and key reuse with a different payload
    yields IDEMPOTENCY_KEY_REUSED instead of an unrelated validation error.
    Service-layer function — handlers never touch db themselves."""
    if not idempotency_key:
        return None
    return _pre_validation_replay(user_id, idempotency_key,
                                  request_hash(items_payload))


def save_receipt_items_idempotent(
    user_id: int, items_payload: dict, idempotency_key: str | None, *,
    item_rows: list[dict], entry_date=None, currency: str = "EUR",
    category: str = "", subcategory: str = "", notes: str = "",
    source_total_eur: float | None = None, merchant: str | None = None,
) -> ReceiptSaveOutcome:
    """Save reviewed receipt items exactly once per Idempotency-Key.

    ``items_payload`` is the client-shaped request (hashed for the claim);
    ``item_rows`` are the server-computed amount_eur rows handed to the
    atomic service save. All idempotency state lives in the shared
    mutation_idempotency table. Orchestration (replay → claim → execute →
    release-on-failure → store) is the shared ``run_idempotent`` scaffold;
    the key is REQUIRED here and validation lives inside
    save_receipt_items, so no ``validate`` step sits between replay and
    claim (identical ordering to the former hand-rolled copy).
    """
    return run_idempotent(
        _ENGINE, int(user_id), items_payload, idempotency_key,
        key_required=lambda: ReceiptIdempotencyInvalid({
            "code": "IDEMPOTENCY_KEY_REQUIRED",
            "message": "An Idempotency-Key header is required to save "
                       "receipt items."}),
        execute=lambda _validated: commands.save_receipt_items(
            int(user_id), item_rows, entry_date=entry_date,
            currency=currency, category=category, subcategory=subcategory,
            notes=notes, source_total_eur=source_total_eur, merchant=merchant),
        outcome=_outcome_and_cache,
        decode=_decode_stored,
        on_error=_map_save_error,
    )
