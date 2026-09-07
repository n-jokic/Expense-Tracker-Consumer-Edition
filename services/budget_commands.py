"""services/budget_commands.py — idempotent Plan budget CRUD (desktop).

Service-owned wrapper around the budget writers in db.py for the desktop
Plan parity slice (5C-1). This module owns the ENTIRE durable idempotency
lifecycle for budget mutations — pre-validation replay/conflict check,
claim via the shared mutation_idempotency machinery (db._claim_idempotency),
result caching, and release on failure — copied verbatim in structure from
services/receipt_commands.py, so the HTTP layer never touches sessions, ORM
rows, or db internals (service-owned-writes law).

Legacy parity (Streamlit Plan → Budgets page, app_pages/budgets.py):
* overall monthly budget — budgets.py:75-96: number input with
  min_value=0.0 capped by MAX_SAVINGS_TARGET (converted to the display
  currency, budgets.py:78-85), stored as ``monthly_budget`` =
  round(to_eur(amount), 4) via save_settings + a data-revision bump
  (budgets.py:90 / q.bump_db_version). amount 0 is the documented "no
  budget" state and the ONLY clear mechanism — saved verbatim as 0.0,
  skipping FX and the cap (currency ignored on the clear).
* per-category budgets — budgets.py:132-161: category + subcategory picker
  ("(entire category)" → subcategory ""), currency picker over
  SUPPORTED_CURRENCIES, budgeted_eur = to_eur(amount, currency, rates),
  db.add_budget upsert + bump (budgets.py:149-159).
* delete — budgets.py:34-49: db.delete_budget (hard delete) + bump
  (budgets.py:43-47).

Validation MIRRORS services/commands.py set_budget (:1922-1961) — category
must be in the user's effective taxonomy, EUR amount within (0, 1_000_000],
year 2000-2100, month 1-12 — but is DUPLICATED here rather than delegated:
set_budget takes no subcategory and no non-EUR currency, both of which the
desktop contract needs. Delegating/merging the two validators is a filed
Optional; do not modify set_budget from this slice.

Failure semantics (receipt_commands pattern):
* key reuse with a different payload → BudgetIdempotencyConflict (409
  IDEMPOTENCY_KEY_REUSED), before any validation runs;
* a claim that exists but has NO stored result (crash between claim and
  write, concurrent same-key loser, undecodable cache entry) is an UNKNOWN
  outcome → BudgetIdempotencyUnknownOutcome (409
  IDEMPOTENCY_UNKNOWN_OUTCOME): never a silent success, never a raw 500;
  the claim is kept so the same key keeps failing until the ledger is
  verified — the client must retry with a NEW key. Crash-window note for
  deletes: if the crashed attempt DID commit, a retry with a NEW key
  yields 404 BUDGET_NOT_FOUND ("possibly already deleted").
* ANY failure of the write itself releases the claim and re-raises. For the
  upsert this is burn-safe because db.add_budget is an upsert-by-scope
  (re-running it cannot double-write); the delete is hard-idempotent for
  the same reason (second attempt finds no row and reports 404);
* rejected inputs → BudgetRejected (422 MUTATION_REJECTED) /
  UnsupportedCurrency (422 UNSUPPORTED_CURRENCY), unknown or unowned
  budgets → BudgetNotFound (404 BUDGET_NOT_FOUND); unexpected exceptions
  propagate unchanged after the release.

Optimistic concurrency (If-Match / revision checks) is NOT applicable to
budget rows: the Budget model has no per-row revision column (db.py:484-498,
uq_budget_scope is the only constraint) and no soft delete — the shared
data-revision bump after each write is what desktop clients refresh on.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from domain.money import MAX_SAVINGS_TARGET, SUPPORTED_CURRENCIES, get_rates, to_eur
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring receipt_commands.OPERATION / 5A-1 import saves).
UPSERT_OPERATION = "plan.budget_upsert"
DELETE_OPERATION = "plan.budget_delete"
OVERALL_OPERATION = "plan.budget_overall"

# set_budget ceiling (commands.py:1947-1949 "flat 1M ceiling").
MAX_BUDGET_EUR = 1_000_000.0
# Overall budget ceiling = legacy widget cap MAX_SAVINGS_TARGET
# (app_pages/budgets.py:78-85 uses it as the number_input max_value).
MAX_OVERALL_BUDGET_EUR = float(MAX_SAVINGS_TARGET)

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your budgets, then retry with a NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class BudgetCommandError(Exception):
    """A budget command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "budget command rejected")
        self.detail = dict(detail)


class BudgetRejected(BudgetCommandError):
    status = 422


class UnsupportedCurrency(BudgetCommandError):
    status = 422


class BudgetNotFound(BudgetCommandError):
    status = 404


class BudgetIdempotencyConflict(BudgetCommandError):
    status = 409


class BudgetIdempotencyInvalid(BudgetCommandError):
    status = 400


class BudgetIdempotencyUnknownOutcome(BudgetCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: BudgetIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: BudgetIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: BudgetIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one budget operation scope (SEPARATE_TXN claim +
    release-on-failure: every budget write below is idempotent by scope, so
    a failed attempt is always burn-safe)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class BudgetSaveOutcome:
    """Detached write result (safe to hold after commit / to replay)."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON).

    Deliberately excludes the FX-derived budgeted_eur, so an exchange-rate
    change between retries keeps a retry a REPLAY instead of a conflict
    (identical rationale to receipt_commands.request_hash).
    """
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> BudgetSaveOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN."""
    # Decode semantics depend only on the budget ErrorMap, not the scope —
    # any of the three operation engines decodes identically.
    decoded = _engine(UPSERT_OPERATION).decode_stored(raw)
    return BudgetSaveOutcome(changed=decoded.changed,
                             revision=decoded.revision,
                             affected_ids=decoded.affected_ids)


def _pre_validation_replay(user_id: int, key: str, req_hash: str,
                           operation: str) -> BudgetSaveOutcome | None:
    """Replay/conflict decision BEFORE any validation (receipt ordering).
    An undecodable stored result maps to UNKNOWN OUTCOME, never a raw error."""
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


def _validate_period(year: int, month: int) -> tuple[int, int]:
    # Mirrors set_budget (commands.py:1950-1957): year 2000-2100, month 1-12.
    try:
        yr, mo = int(year), int(month)
    except (TypeError, ValueError) as exc:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": "Budget period must be a valid year/month."}) from exc
    if not (2000 <= yr <= 2100 and 1 <= mo <= 12):
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": "Budget period out of range (year 2000-2100, "
                       "month 1-12)."})
    return yr, mo


def _converted_eur(user_id: int, amount, currency: str,
                   cap: float) -> float:
    """Validate a positive finite amount and convert it to EUR with the
    user's rates (server-side FX truth, never a client-derived EUR value);
    enforce the (0, cap] EUR ceiling AFTER conversion (set_budget
    semantics: commands.py:1943-1949)."""
    try:
        value = float(amount)
    except (TypeError, ValueError) as exc:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": "Budget amount must be numeric."}) from exc
    if not math.isfinite(value) or value <= 0:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": "Budget amount must be > 0."})
    budgeted_eur = round(to_eur(value, currency, _user_rates(user_id)), 4)
    if not math.isfinite(budgeted_eur) or budgeted_eur <= 0 or budgeted_eur > cap:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": f"Budget must convert to within (0, {cap:,.0f}] EUR."})
    return budgeted_eur


# ── Commands ──────────────────────────────────────────────────────────────────

def upsert_budget(user_id: int, *, year: int, month: int, category: str,
                  subcategory: str = "", amount: float = 0.0,
                  currency: str = "EUR",
                  idempotency_key: str | None = None) -> BudgetSaveOutcome:
    """Upsert one monthly budget row exactly once per Idempotency-Key.

    Validation mirrors set_budget (commands.py:1922-1961, duplicated — see
    module docstring): category ∈ effective_taxonomy, subcategory "" or in
    the category's sub list, period 2000-2100 / 1-12, EUR amount within
    (0, 1_000_000] AFTER user-rate conversion. The write itself is
    db.add_budget (upsert-by-scope + audit + IntegrityError race handling,
    db.py:3239-3282); the shared data revision is bumped afterwards
    (set_budget precedent: add first, then one bump).
    """
    payload = {"year": year, "month": month, "category": category,
               "subcategory": subcategory, "amount": amount,
               "currency": currency}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      UPSERT_OPERATION) \
        if idempotency_key else None
    if replayed is not None:
        return replayed

    code = _validate_currency(currency)
    yr, mo = _validate_period(year, month)
    cat = str(category or "").strip()
    sub = str(subcategory or "").strip()
    from db import effective_taxonomy
    categories, subcategories = effective_taxonomy(int(user_id))
    if cat not in categories:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": f"Unknown budget category: {cat!r}"})
    if sub and sub not in (subcategories.get(cat) or []):
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": f"Unknown subcategory {sub!r} for category {cat!r}"})
    budgeted_eur = _converted_eur(user_id, amount, code, MAX_BUDGET_EUR)

    _marker, replay = _engine(UPSERT_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        # Decoding happens OUTSIDE the release path: an undecodable claim
        # must stay in place (the outcome is unknown; the key must not be
        # silently reused).
        return _decode_stored(replay)

    try:
        import db as db_module
        row_id = db_module.add_budget(int(user_id), {
            "year": yr, "month": mo, "category": cat, "subcategory": sub,
            "budgeted_eur": budgeted_eur,
        })
        revision = db_module.bump_data_revision(int(user_id))
    except Exception:
        # ANY failure means the command committed NOTHING durable that a
        # retry would duplicate: add_budget is an upsert-by-scope and the
        # bump is a single statement — release so the SAME key can retry.
        if idempotency_key:
            _engine(UPSERT_OPERATION).release_on_failure(
                int(user_id), idempotency_key)
        raise

    outcome = BudgetSaveOutcome(changed=True, revision=int(revision),
                                affected_ids=(str(int(row_id)),))
    if idempotency_key:
        _engine(UPSERT_OPERATION).store_result(
            int(user_id), idempotency_key, req_hash,
            {"changed": outcome.changed, "revision": outcome.revision,
             "affected_ids": list(outcome.affected_ids)})
    return outcome


def delete_budget_checked(user_id: int, budget_id: int,
                          idempotency_key: str | None = None
                          ) -> BudgetSaveOutcome:
    """Hard-delete one owned budget row exactly once per Idempotency-Key.

    Unknown or unowned ids → BudgetNotFound (404 BUDGET_NOT_FOUND) with a
    message noting the row may have already been deleted (a retry with a
    NEW key after a crashed-but-committed delete lands here legitimately).

    Crash-window semantics (receipts pattern): if a stored claim exists but
    has NO stored result, the outcome is unknown → 409
    IDEMPOTENCY_UNKNOWN_OUTCOME; the client must retry with a NEW key. The
    claim IS released when the delete itself fails or finds nothing, since
    delete_budget is a hard idempotent delete (second attempt = 404, never a
    double write).
    """
    payload = {"budget_id": int(budget_id)}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      DELETE_OPERATION) \
        if idempotency_key else None
    if replayed is not None:
        return replayed

    _marker, replay = _engine(DELETE_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        # A claim without a decodable stored result stays UNKNOWN — the
        # prior delete may or may not have committed.
        return _decode_stored(replay)

    try:
        import db as db_module
        deleted = bool(db_module.delete_budget(int(user_id), int(budget_id)))
        if not deleted:
            if idempotency_key:
                _engine(DELETE_OPERATION).release_on_failure(
                    int(user_id), idempotency_key)
            raise BudgetNotFound({
                "code": "BUDGET_NOT_FOUND",
                "message": "Budget not found (possibly already deleted)."})
        revision = int(db_module.bump_data_revision(int(user_id)))
    except BudgetCommandError:
        raise
    except Exception:
        if idempotency_key:
            _engine(DELETE_OPERATION).release_on_failure(
                int(user_id), idempotency_key)
        raise

    outcome = BudgetSaveOutcome(changed=True, revision=revision,
                                affected_ids=(str(int(budget_id)),))
    if idempotency_key:
        _engine(DELETE_OPERATION).store_result(
            int(user_id), idempotency_key, req_hash,
            {"changed": outcome.changed, "revision": outcome.revision,
             "affected_ids": list(outcome.affected_ids)})
    return outcome


def set_overall_budget(user_id: int, *, amount: float,
                       currency: str = "EUR",
                       idempotency_key: str | None = None
                       ) -> BudgetSaveOutcome:
    """Set or CLEAR the overall monthly budget (legacy budgets.py:75-96).

    amount 0 = "no overall budget": the legacy number_input's
    min_value=0.0 with a plain save of 0 is the ONLY clear mechanism the
    product has (budgets.py:82-95, stored as monthly_budget=0.0 which the
    page renders as its documented no-budget state), so 0 short-circuits
    PAST currency validation, FX conversion and the cap — currency is
    IGNORED when amount == 0 (there is nothing to convert). Positive
    amounts convert to EUR with the user's rates and are capped to
    (0, 10_000_000] EUR (MAX_SAVINGS_TARGET, the legacy widget ceiling,
    budgets.py:78-85). Rejected inputs release nothing durable (a failed
    save_settings wrote nothing), so the claim is always released on
    failure and the same key can retry.
    """
    payload = {"amount": amount, "currency": currency}
    req_hash = request_hash(payload)
    replayed = _pre_validation_replay(user_id, idempotency_key, req_hash,
                                      OVERALL_OPERATION) \
        if idempotency_key else None
    if replayed is not None:
        return replayed

    try:
        value = float(amount)
    except (TypeError, ValueError) as exc:
        raise BudgetRejected({
            "code": "MUTATION_REJECTED",
            "message": "Budget amount must be numeric."}) from exc
    if math.isfinite(value) and value == 0.0:
        # Clear ("no overall budget"): currency is not consulted and the
        # cap does not apply to the clear (legacy parity, budgets.py:82-95).
        monthly_budget = 0.0
    else:
        code = _validate_currency(currency)
        monthly_budget = _converted_eur(user_id, value, code,
                                        MAX_OVERALL_BUDGET_EUR)

    _marker, replay = _engine(OVERALL_OPERATION).claim(
        int(user_id), idempotency_key, req_hash) \
        if idempotency_key else (None, None)
    if replay is not None:
        return _decode_stored(replay)

    try:
        import db as db_module
        db_module.save_settings(int(user_id),
                                {"monthly_budget": monthly_budget})
        revision = int(db_module.bump_data_revision(int(user_id)))
    except Exception:
        if idempotency_key:
            _engine(OVERALL_OPERATION).release_on_failure(
                int(user_id), idempotency_key)
        raise

    outcome = BudgetSaveOutcome(changed=True, revision=revision,
                                affected_ids=())
    if idempotency_key:
        _engine(OVERALL_OPERATION).store_result(
            int(user_id), idempotency_key, req_hash,
            {"changed": outcome.changed, "revision": outcome.revision,
             "affected_ids": list(outcome.affected_ids)})
    return outcome


def list_budget_rows(user_id: int, year: int | None = None,
                     month: int | None = None,
                     limit: int = 500) -> list[dict]:
    """User-scoped budget rows for one month, sorted by (category,
    subcategory), budgeted_eur rounded to 2dp (display parity with the
    legacy budgets page listing). Missing year/month default to the
    current month (the page's _today anchoring). Read-only — no bump."""
    today = date.today()
    yr = int(year) if year is not None else today.year
    mo = int(month) if month is not None else today.month
    from db import get_budgets
    frame = get_budgets(int(user_id))
    if frame.empty:
        return []
    rows = frame[(frame["year"] == yr) & (frame["month"] == mo)]
    rows = rows.sort_values(["category", "subcategory"], kind="stable")
    return [{
        "id": int(row["id"]),
        "year": int(row["year"]),
        "month": int(row["month"]),
        "category": str(row["category"] or ""),
        "subcategory": str(row["subcategory"] or ""),
        "budgeted_eur": round(float(row["budgeted_eur"] or 0.0), 2),
    } for _, row in rows.head(max(1, int(limit))).iterrows()]
