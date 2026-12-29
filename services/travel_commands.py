"""services/travel_commands.py — idempotent desktop trip mutations (Wave 7).

Service-owned wrapper around db's trip delegates (db.add_trip /
db.update_trip / db.delete_trip, db.py:2536-2592) for the desktop Travel
endpoints. The structure mirrors services/household_commands.py (which
followed services/settings_commands.py / savings_commands.py), so the HTTP
layer never touches sessions, ORM rows, or db internals (the
service-owned-writes law): claim-first durable idempotency via
services/idempotency.py, SEPARATE_TXN claims, and run_idempotent's DEFAULT
release_on_error=True for EVERY wrapper — the 5E-0b engine invariant. Each
delegate is all-or-nothing (deterministic guards raise or return False in a
read-only session before any write; the write commits in the delegate's own
transaction), so a PRE-commit failed attempt gives the key back burn-safely
and a same-key retry re-executes into the SAME rejection; a failure past the
_PostCommitGuard's latch (db.add_trip / db.update_trip / db.delete_trip each
commit an ORM write-carrying transaction) NEVER releases: the same-key retry
replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME instead of re-running against
moved state.

The data-revision bump rides the wrapper's write flow
(db.bump_data_revision after each successful write — the legacy page bumps
the same counter after every trip mutation via q.bump_db_version;
settings_commands precedent). Trips carry NO client-CAS revision parameter,
so no optimistic-concurrency check exists on this surface (reported, not
invented).

Legacy parity anchors (app_pages/travel.py):

* ``create``   — the legacy @st.dialog new-trip form: the name is stripped,
  and a blank name OR an inverted date range is the single legacy form guard
  "A name and a valid date range are required."; participants arrive
  comma-separated in the legacy UI and are stored as a list; the
  local-currency selectbox (dest_currency) is restricted to
  SUPPORTED_CURRENCIES; the envelope is EUR-denominated with
  0 <= envelope_eur <= domain.money.MAX_AMOUNT (the legacy number_input
  bounds; sync's guard wording "envelope_eur must be >= 0 and <= {MAX_AMOUNT:g}"
  is reused verbatim). envelope_currency stays None exactly like the legacy
  dialog (which never passes the key — the reader falls back to "EUR"); when
  a caller does send one it must be a supported code.
* ``update``   — ONLY the keys the legacy page ever sends:
  ``checklist_json`` (the packing-checklist expander: add / toggle items)
  and ``destination`` + ``participants_json`` (the "Use this location"
  pick). A GENERIC trip edit (envelope / dates / name after creation) is
  DELIBERATELY ABSENT — the legacy page has none, and none is invented.
  Checklist/participant item validation mirrors sync_core's validators with
  their exact wording ("participants_json must be a list of short strings" /
  "checklist_json must be a list of {text, done} items", 100-item cap,
  sync_core.STR_MAX per string) so service-validated rows are always
  sync-clean.
* ``delete``   — the legacy Delete button: db.delete_trip's SOFT delete
  (deleted_at stamp, revision+1) which UNLINKS all of the user's expenses
  pointing at the trip in the same transaction. False (missing or
  already-deleted trip, or not the owner's — the delegate scopes by
  user_id) → the typed 404 TRIP_NOT_FOUND.

Travel budget settings (NJO-45) use the one-transaction runner of
services/plan_commands.py, with a revision over the two stored fields.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timezone

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)
from services.plan_commands import (PlanOutcome, check_revision, rejected,
                                    run_plan_command)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring household_commands' scopes).
CREATE_OPERATION = "travel.create"
UPDATE_OPERATION = "travel.update"
DELETE_OPERATION = "travel.delete"

# Sync validator parity (sync_core._validate_payload): items cap and the
# per-string cap. Imported lazily inside the validators so the desktop
# server never pays the sync/db-coupled module import at startup.
_CHECKLIST_CAP = 100
_PARTICIPANTS_CAP = 100

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your trips, then retry with a NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class TravelCommandError(Exception):
    """A travel command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "travel command rejected")
        self.detail = dict(detail)


class TravelNotFound(TravelCommandError):
    status = 404


class TravelRejected(TravelCommandError):
    status = 422


class TravelIdempotencyConflict(TravelCommandError):
    status = 409


class TravelIdempotencyInvalid(TravelCommandError):
    status = 400


class TravelIdempotencyUnknownOutcome(TravelCommandError):
    status = 409


class TravelRevisionRequired(TravelCommandError):
    status = 428


class TravelRevisionConflict(TravelCommandError):
    status = 409


def _expected_revision(if_match: str | None) -> str:
    if if_match is None:
        raise TravelRevisionRequired({
            "code": "TRIP_REVISION_REQUIRED",
            "message": "If-Match revision is required"})
    return if_match.strip().strip('"')


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: TravelIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: TravelIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: TravelIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one travel operation scope (SEPARATE_TXN claim +
    release-on-failure: every delegated command below is all-or-nothing, so
    a failed attempt is always burn-safe — PRE-commit failures release;
    POST-commit failures keep the claim per the engine's 5E-0b latch)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class TravelOutcome:
    """Detached write result (safe to hold after commit / to replay).

    ``trip_id`` is populated for every trip-scoped outcome (create returns
    the new id; update/delete echo the path id); ``revision`` is the
    server-side data_revision bump (None for no-ops); ``message`` carries
    the legacy wording where the legacy page shows one (the create flash)
    so a keyed replay renders the identical response."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    trip_id: str | None = None
    message: str | None = None


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON, allow_nan=False).

    Identical composition to household/settings commands: the hash covers
    only what the client sent, so a retry with the same payload is a REPLAY
    even if stored state moved."""
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> TravelOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN.

    The cache is the shared ``{"changed", "revision", "affected_ids"}`` shape
    plus the travel-specific ``trip_id`` / ``message`` strings (the
    documented richer-payload variance, as with dashboards/household)."""
    base = _engine(CREATE_OPERATION).decode_stored(raw)
    for field in ("trip_id", "message"):
        value = raw.get(field)
        if value is not None and not isinstance(value, str):
            raise TravelIdempotencyUnknownOutcome(dict(_UNKNOWN_DETAIL))
    return TravelOutcome(changed=base.changed,
                         revision=base.revision,
                         affected_ids=base.affected_ids,
                         trip_id=raw.get("trip_id"),
                         message=raw.get("message"))


def _outcome_and_cache(result: TravelOutcome) -> tuple[TravelOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    return result, {"changed": result.changed, "revision": result.revision,
                    "affected_ids": list(result.affected_ids),
                    "trip_id": result.trip_id,
                    "message": result.message}


def _map_delegate_error(exc: Exception) -> Exception | None:
    """Command/delegate guards → wire-ready typed rejections. Typed travel
    errors (raised inside execute — e.g. db.update_trip / db.delete_trip
    returning False) pass through; a stray ValueError maps to 422
    MUTATION_REJECTED; anything else re-raises raw (the scaffold's release
    still applies)."""
    if isinstance(exc, TravelCommandError):
        return exc
    from db import StaleTripError
    if isinstance(exc, StaleTripError):
        return TravelRevisionConflict({
            "code": "TRIP_REVISION_CONFLICT",
            "message": "This trip was changed elsewhere, so nothing was "
                       "saved. Check the current values and try again."})
    if isinstance(exc, ValueError):
        return TravelRejected({
            "code": "MUTATION_REJECTED", "message": str(exc)})
    return None


# ── Validators (legacy form guards + sync validator parity) ──────────────────

_LEGACY_RANGE_GUARD = "A name and a valid date range are required."


def _as_date(value) -> date | None:
    """Coerce a client date (date passthrough, ISO string, or None); a
    malformed value is the legacy guard (the legacy st.date_input cannot
    produce one, but the API can)."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise TravelRejected({
                "code": "MUTATION_REJECTED", "message": _LEGACY_RANGE_GUARD})
    raise TravelRejected({
        "code": "MUTATION_REJECTED", "message": _LEGACY_RANGE_GUARD})


def _currency_code(value) -> str:
    """Normalize + validate a currency against SUPPORTED_CURRENCIES with the
    settings surface's exact wording (the legacy selectbox only ever offers
    the supported codes)."""
    from domain.money import SUPPORTED_CURRENCIES
    code = str(value or "").strip().upper()
    if code not in SUPPORTED_CURRENCIES:
        raise TravelRejected({
            "code": "MUTATION_REJECTED",
            "message": f"Unsupported currency '{code}'. Choose one "
                       f"of: {', '.join(SUPPORTED_CURRENCIES)}."})
    return code


def _bounded_envelope(value, field: str) -> float:
    """0..MAX_AMOUNT float guard with sync's exact trip wording
    (sync_core: "envelope_eur must be >= 0 and <= {MAX_AMOUNT:g}")."""
    from domain.money import MAX_AMOUNT
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise TravelRejected({
            "code": "MUTATION_REJECTED",
            "message": f"{field} must be >= 0 and <= {MAX_AMOUNT:g}"})
    if not 0 <= amount <= MAX_AMOUNT:
        raise TravelRejected({
            "code": "MUTATION_REJECTED",
            "message": f"{field} must be >= 0 and <= {MAX_AMOUNT:g}"})
    return amount


def _clean_participants(value) -> list[str]:
    """Sync validator parity, exact wording (sync_core: list, 100 cap,
    short strings)."""
    from sync_core import STR_MAX
    if (not isinstance(value, list) or len(value) > _PARTICIPANTS_CAP
            or any(not isinstance(item, str) or len(item) > STR_MAX
                   for item in value)):
        raise TravelRejected({
            "code": "MUTATION_REJECTED",
            "message": "participants_json must be a list of short strings"})
    return list(value)


def _clean_checklist(value) -> list[dict]:
    """Sync validator parity, exact wording (sync_core: list, 100 cap, items
    limited to {text, done} with a short str text and a bool done)."""
    from sync_core import STR_MAX
    if (not isinstance(value, list) or len(value) > _CHECKLIST_CAP
            or any(not isinstance(item, dict)
                   or set(item) - {"text", "done"}
                   or not isinstance(item.get("text", ""), str)
                   or len(item.get("text", "")) > STR_MAX
                   or not isinstance(item.get("done", False), bool)
                   for item in value)):
        raise TravelRejected({
            "code": "MUTATION_REJECTED",
            "message": "checklist_json must be a list of {text, done} items"})
    return [{"text": item.get("text", ""), "done": item.get("done", False)}
            for item in value]


# ── Commands ──────────────────────────────────────────────────────────────────

def create_trip(user_id: int, *, name: str, destination: str = "",
                start_date=None, end_date=None, envelope_eur: float = 0.0,
                envelope_amount: float | None = None,
                envelope_currency: str | None = None,
                dest_currency: str = "EUR", participants=None,
                checklist=None,
                idempotency_key: str | None = None) -> TravelOutcome:
    """Create a trip (db.add_trip: uuid4 id, revision=1, audit CREATE) and
    bump the data revision (legacy q.bump_db_version parity). Guards mirror
    the legacy new-trip dialog: a blank name or inverted range is the exact
    legacy guard, currencies must be supported, the envelope is bounded by
    MAX_AMOUNT, and the participants/checklist payloads must satisfy the
    sync validators (the stored rows stay sync-clean by construction)."""
    payload = {"name": name, "destination": destination,
               "start_date": start_date, "end_date": end_date,
               "envelope_eur": envelope_eur,
               "envelope_amount": envelope_amount,
               "envelope_currency": envelope_currency,
               "dest_currency": dest_currency,
               "participants": participants, "checklist": checklist}

    def _validate() -> dict:
        clean_name = str(name or "").strip()
        start = _as_date(start_date)
        end = _as_date(end_date)
        if not clean_name or (start is not None and end is not None
                              and end < start):
            raise TravelRejected({
                "code": "MUTATION_REJECTED", "message": _LEGACY_RANGE_GUARD})
        if start is not None and start.year < 1900:
            raise TravelRejected({
                "code": "MUTATION_REJECTED",
                "message": "The start date must be in 1900 or later."})
        row = {
            "name": clean_name,
            "destination": str(destination or "").strip(),
            "start_date": start,
            "end_date": end,
            "envelope_eur": _bounded_envelope(envelope_eur, "envelope_eur"),
            "dest_currency": _currency_code(dest_currency),
            "participants_json": _clean_participants(
                [] if participants is None else participants),
            "checklist_json": _clean_checklist(
                [] if checklist is None else checklist),
        }
        if envelope_amount is not None:
            row["envelope_amount"] = _bounded_envelope(envelope_amount,
                                                       "envelope_amount")
        if envelope_currency is not None:
            # None stays None (legacy dialog parity — the reader falls back
            # to "EUR"); a supplied code must be supported.
            row["envelope_currency"] = _currency_code(envelope_currency)
        return row

    def _execute(row: dict) -> TravelOutcome:
        import db as db_module
        trip_id = str(db_module.add_trip(int(user_id), row))
        revision = db_module.bump_data_revision(int(user_id))
        return TravelOutcome(
            changed=True, revision=revision, affected_ids=(trip_id,),
            trip_id=trip_id, message=f"Trip **{row['name']}** created.")

    return run_idempotent(
        _engine(CREATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def update_trip(user_id: int, trip_id: str, *, checklist=None,
                destination=None, participants=None,
                latitude: float | None = None, longitude: float | None = None,
                if_match: str | None = None,
                idempotency_key: str | None = None) -> TravelOutcome:
    """The ONLY legacy-sent update keys: checklist_json (packing checklist
    add/toggle) and destination + participants_json (the destination pick).
    The coordinates belong to the destination: a new destination without
    coordinates clears the old ones, so the weather is never for another place.
    A generic trip edit (envelope/dates/name) is deliberately absent — the
    legacy page has none. An empty update is rejected without touching
    ownership; otherwise db.update_trip's user scoping IS the ownership
    check and its False is the typed 404 TRIP_NOT_FOUND (a deterministic
    PRE-commit rejection — the read-only delegate session never latches the
    guard — so the claim releases and a same-key retry rejects again)."""
    payload = {"trip_id": str(trip_id), "checklist": checklist,
               "destination": destination, "participants": participants}
    expected = _expected_revision(if_match)
    if latitude is not None or longitude is not None:
        payload |= {"latitude": latitude, "longitude": longitude}

    def _validate() -> dict:
        if (latitude is None) != (longitude is None) or (
                latitude is not None and destination is None):
            raise TravelRejected({
                "code": "MUTATION_REJECTED",
                "message": "Coordinates need a destination, a latitude and "
                           "a longitude."})
        updates: dict = {}
        if checklist is not None:
            updates["checklist_json"] = _clean_checklist(checklist)
        if destination is not None:
            from sync_core import STR_MAX
            clean = str(destination).strip()
            if len(clean) > STR_MAX:
                # sync string guard wording (sync_core: "{k} too long")
                raise TravelRejected({
                    "code": "MUTATION_REJECTED",
                    "message": "destination too long"})
            updates |= {
                "destination": clean, "latitude": latitude,
                "longitude": longitude,
                "geocoded_at": (datetime.now(timezone.utc).replace(tzinfo=None)
                                if latitude is not None else None)}
        if participants is not None:
            updates["participants_json"] = _clean_participants(participants)
        if not updates:
            raise TravelRejected({
                "code": "MUTATION_REJECTED",
                "message": "Nothing to update."})
        return updates

    def _execute(updates: dict) -> TravelOutcome:
        import db as db_module
        if not db_module.update_trip(int(user_id), str(trip_id), updates,
                                     expected):
            raise TravelNotFound({
                "code": "TRIP_NOT_FOUND", "message": "Trip not found."})
        revision = db_module.bump_data_revision(int(user_id))
        return TravelOutcome(changed=True, revision=revision,
                             affected_ids=(str(trip_id),),
                             trip_id=str(trip_id))

    return run_idempotent(
        _engine(UPDATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def delete_trip(user_id: int, trip_id: str, *,
                if_match: str | None = None,
                idempotency_key: str | None = None) -> TravelOutcome:
    """Soft-delete a trip and unlink its expenses (db.delete_trip: deleted_at
    stamp, revision+1, the user's Expense rows dereferenced — all in the
    delegate's one transaction, audit DELETE) plus the wrapper's data
    revision bump. The delegate's False (missing / already-deleted / not the
    owner's trip) is the typed 404 TRIP_NOT_FOUND; a keyed SUCCESS replays
    byte-identically while a keyless delete-again reports the 404."""
    payload = {"trip_id": str(trip_id)}
    expected = _expected_revision(if_match)

    def _execute(_validated) -> TravelOutcome:
        import db as db_module
        if not db_module.delete_trip(int(user_id), str(trip_id), expected):
            raise TravelNotFound({
                "code": "TRIP_NOT_FOUND", "message": "Trip not found."})
        revision = db_module.bump_data_revision(int(user_id))
        return TravelOutcome(changed=True, revision=revision,
                             affected_ids=(str(trip_id),),
                             trip_id=str(trip_id), message="Trip deleted.")

    return run_idempotent(
        _engine(DELETE_OPERATION), int(user_id), payload, idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


# ── Travel budget settings ────────────────────────────────────────────────────

def _category_key(value: str) -> str:
    """Stored form of a pair: "Food" and "Food › (all)" become "Food › "."""
    category, _, subcategory = str(value or "").partition("›")
    subcategory = subcategory.strip()
    if subcategory == "(all)":
        subcategory = ""
    return f"{category.strip()} › {subcategory}"


def travel_pairs(settings: dict) -> list[str]:
    from domain.money import DEFAULT_TRAVEL_CATEGORIES
    return settings.get("travel_categories") or DEFAULT_TRAVEL_CATEGORIES


def budget_settings(user_id: int) -> dict:
    """The yearly budget, the categories that count as travel, and the
    choices. An entry that is stored but no longer a category stays a choice,
    because it still counts and a save must not drop it unseen."""
    import db as db_module
    settings = db_module.get_settings(int(user_id))
    order, subcategories = db_module.effective_taxonomy(int(user_id))
    options = [f"{name} › " for name in order] + [
        f"{name} › {sub}" for name in order for sub in subcategories[name]]
    selected = []
    for value in travel_pairs(settings):
        # A bare name that is not a category is an old subcategory entry.
        bare = "›" not in str(value) and value not in order
        selected.append(str(value) if bare else _category_key(value))
    selected = list(dict.fromkeys(selected))
    return {"budget_eur": _budget(settings), "categories": selected,
            "options": options + [v for v in selected if v not in options],
            "revision": _budget_revision(settings)}


def _budget(settings: dict) -> float:
    value = float(settings.get("travel_budget") or 0.0)
    return value if math.isfinite(value) else 0.0


def _budget_revision(settings: dict) -> str:
    return canonical_request_hash({
        "budget": _budget(settings),
        "categories": settings.get("travel_categories")})


def save_budget_settings(user_id: int, budget_eur: float,
                         categories: list[str], *, if_match: str | None,
                         idempotency_key: str | None) -> PlanOutcome:
    import db as db_module

    def execute(session, options):
        check_revision(if_match, _budget_revision(
            db_module.get_settings(int(user_id), session=session)), "TRAVEL")
        unknown = [value for value in categories if value not in options]
        if unknown:
            raise rejected(f"{unknown[0]!r} is not one of your categories.")
        db_module.save_settings(int(user_id), {
            "travel_budget": float(budget_eur),
            "travel_categories": list(dict.fromkeys(categories))},
            session=session)
        return True, (), "Travel budget saved."

    return run_plan_command(
        user_id, "travel.settings",
        {"budget_eur": budget_eur, "categories": categories}, idempotency_key,
        prepare=lambda: budget_settings(user_id)["options"], execute=execute)
