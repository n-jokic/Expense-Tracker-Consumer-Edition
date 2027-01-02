"""services/settings_commands.py — idempotent desktop settings mutations (5G-G3).

Service-owned wrapper around db's settings delegates (db.save_settings,
db.update_user_display_name, db.bump_data_revision) for the desktop Settings
endpoints. The structure mirrors services/household_commands.py (which
followed services/savings_commands.py / services/budget_commands.py), so the
HTTP layer never touches sessions, ORM rows, or db internals (the
service-owned-writes law): claim-first durable idempotency via
services/idempotency.py, SEPARATE_TXN claims, and run_idempotent's DEFAULT
release_on_error=True — the 5E-0b engine invariant. The db delegates are
each a single all-or-nothing transaction, so a PRE-commit failed attempt
gives the key back burn-safely and a same-key retry re-executes into the
SAME rejection; a failure past the _PostCommitGuard latch NEVER releases
(the retry replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME). The data_revision
bump rides the write's own transaction (the legacy page bumps the same
counter after its settings/display-name saves via q.bump_db_version).

Optimistic concurrency (NJO-10): both GETs return a ``revision`` and both
PATCHes require it back as ``if_match``. It is a digest of the stored fields
that the surface edits, so an unrelated write (an expense, a budget) never
conflicts, while a save from the legacy pages does. A missing revision is
428 SETTINGS_REVISION_REQUIRED, a stale one 409 SETTINGS_REVISION_CONFLICT.
The check and the write share one transaction. ``if_match`` is not part of
the idempotency hash, so a same-key retry of a committed save replays.

Scope (5G-G3, deliberately minimal — parity with the legacy Currency +
Account tabs' editable core):

* ``settings.update``      — PATCH /settings: display_name (User row — the
  storage TRUTH: db.update_user_display_name, exactly what the legacy
  Account tab calls, never duplicated into the settings JSON),
  currency (settings row ``default_currency``) and rates (the legacy manual
  rate map ``currency_rates``, "1 EUR = X"). Everything else the legacy page
  edits (password, SMTP/GitHub/IMAP/AI credentials, budgets, fun money,
  categories, sync, ML) is OUT OF SCOPE — the request model rejects it.
* ``settings.rates_refresh`` — POST /settings/rates/refresh: the legacy
  "Refresh rates now" button. On fetch FAILURE the outcome is a successful
  200 with changed=False and the EXACT legacy message
  ("Couldn't reach the rate service — keeping your last known rates.") —
  never a 5xx and never a wipe of the stored rates (decision 7); the failed
  outcome is cached, so a keyed retry replays it byte-identically. On
  success the fresh rates are MERGED into the stored map (legacy
  refresh_rates_if_due semantics: last-known values survive for currencies
  the providers did not return) and ``rates_updated_at`` is stamped.

Wave 8-B adds the AI-assistant surface (parity target
app_pages/settings_ai.py) — THE SECRETS SURFACE:

* ``settings.ai_view``      — GET /settings/ai: the NON-SECRET projection
  only (provider, api family, base/model, local model + GPU layers, the
  local runtime status via llm.local_runtime_status — Streamlit-free,
  verified — and the boolean ``api_key_set``). The stored ciphertext ai_api_key_enc has NO field; it
  can never reach the wire.
* ``settings.ai_update``    — PATCH /settings/ai: validates and writes the
  non-secret fields via db.save_settings (the audited delegate — audit rows
  carry written-key NAMES only, never values); the API key takes a
  dedicated typed path that encrypts IMMEDIATELY (crypto.encrypt_str) and
  NEVER enters the idempotency payload hash, the outcome cache, logs, or
  audit details. Blank/absent key = keep the stored key (the legacy form
  has NO clear affordance — "Leave blank to keep the existing key", written
  only ``if ai_key:``).

  THE KEY-HASH DESIGN (load-bearing): the claim must distinguish "set key
  A" from "set key B" WITHOUT hashing the raw key into a durable claim —
  a naive placeholder would let a second different key silently replay the
  first response, and key B would never be stored. The hashed payload
  therefore carries ``"<set:<fingerprint>>"`` where fingerprint =
  ``api_key_fingerprint(raw)`` — a SHA-256 over a CONSTANT domain-separated
  salt plus the key (see its docstring for why the salt is constant, not
  server-random). Different keys → different fingerprints → the same
  Idempotency-Key with a different key is a 409 IDEMPOTENCY_KEY_REUSED;
  the same key retried replays byte-identically. The raw key exists only
  inside the ``validate`` closure, which encrypts it pre-claim.
* ``settings.ai_test_summary`` — POST /settings/ai/test-summary: the legacy
  "Test summary" button against the SAVED settings (the legacy merged
  unsaved form drafts; the desktop client saves first, then tests — the
  same effective inputs, reported in the ledger). llm.generate_summary runs
  with the legacy's exact sample figures; no provider configured → the
  legacy's exact fallback message; a failure → llm.local_diagnostic() or
  the fallback, composed like the legacy warning. The outcome (summary or
  message) is cached, so a keyed retry replays WITHOUT a second LLM call.

There is no cloud OCR setting: receipts are only read on this PC (ADR-032).

The live fetch goes through rates.fetch_live_rates (Frankfurter primary,
open.er-api fallback, offline-safe None); tests monkeypatch
rates.urllib.request.urlopen (the tests/test_rates.py convention).
services/daily_jobs.py calls rates_refresh too, when the rates are old.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring household_commands' scopes).
UPDATE_OPERATION = "settings.update"
RATES_REFRESH_OPERATION = "settings.rates_refresh"
AI_UPDATE_OPERATION = "settings.ai_update"
AI_TEST_SUMMARY_OPERATION = "settings.ai_test_summary"

# Decision 7 (pinned): a failed rate refresh is a SUCCESSFUL request whose
# outcome is changed=false with this exact legacy message — the stored rates
# stay untouched and the outcome is cached for keyed replays.
RATES_REFRESH_FAILURE_MESSAGE = ("Couldn't reach the rate service — keeping "
                                 "your last known rates.")

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your settings, then retry with a NEW key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}


class SettingsCommandError(Exception):
    """A settings command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "settings command rejected")
        self.detail = dict(detail)


class SettingsRejected(SettingsCommandError):
    status = 422


class SettingsIdempotencyConflict(SettingsCommandError):
    status = 409


class SettingsIdempotencyInvalid(SettingsCommandError):
    status = 400


class SettingsIdempotencyUnknownOutcome(SettingsCommandError):
    status = 409


class SettingsRevisionRequired(SettingsCommandError):
    status = 428


class SettingsRevisionConflict(SettingsCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: SettingsIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: SettingsIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: SettingsIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one settings operation scope (SEPARATE_TXN claim +
    release-on-failure: every delegated command below is all-or-nothing, so
    a failed attempt is always burn-safe — PRE-commit failures release;
    POST-commit failures keep the claim per the engine's 5E-0b latch)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class SettingsOutcome:
    """Detached write result (safe to hold after commit / to replay).

    ``revision`` is the server-side data_revision bump (None for no-ops and
    failed refreshes); ``message`` carries the legacy success/failure wording
    so a keyed replay renders the identical response."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    message: str | None = None


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON, allow_nan=False).

    Identical composition to savings/budget/household commands: the hash
    covers only what the client sent (currency / rates / display name), so a
    retry with the same payload is a REPLAY even if stored state moved."""
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> SettingsOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN.

    The cache is the shared ``{"changed", "revision", "affected_ids"}`` shape
    plus the settings-specific ``message`` string (the documented
    richer-payload variance, as with dashboards/household); the base shape
    is validated by the engine's decoder, the optional string here."""
    base = _engine(UPDATE_OPERATION).decode_stored(raw)
    value = raw.get("message")
    if value is not None and not isinstance(value, str):
        raise SettingsIdempotencyUnknownOutcome(dict(_UNKNOWN_DETAIL))
    return SettingsOutcome(changed=base.changed,
                           revision=base.revision,
                           affected_ids=base.affected_ids,
                           message=value)


def _outcome_and_cache(result: SettingsOutcome) -> tuple[SettingsOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    return result, {"changed": result.changed, "revision": result.revision,
                    "affected_ids": list(result.affected_ids),
                    "message": result.message}


def _map_delegate_error(exc: Exception) -> Exception | None:
    """Delegate guards → wire-ready typed rejections. A ValueError guard
    (currency/rate validation that slipped past the transport) maps to 422
    MUTATION_REJECTED; anything else re-raises raw (the scaffold's release
    still applies)."""
    if isinstance(exc, ValueError):
        return SettingsRejected({
            "code": "MUTATION_REJECTED", "message": str(exc)})
    return None


def _fetch_rates() -> dict | None:
    """Live EUR-based rates via the LEGACY fetcher (rates.fetch_live_rates).

    Returns ``{code: rate}`` or None when nothing usable was retrieved
    (offline)."""
    from rates import fetch_live_rates
    return fetch_live_rates()


def _core_revision(settings: dict, display_name: str | None) -> str:
    """Revision of the fields that PATCH /settings edits."""
    return canonical_request_hash({
        "default_currency": settings.get("default_currency"),
        "currency_rates": settings.get("currency_rates"),
        "display_name": display_name or ""})


def _ai_revision(settings: dict) -> str:
    """Revision of the fields that PATCH /settings/ai edits. The encrypted
    key is included, so a key change elsewhere conflicts too. The digest
    reveals neither the key nor its ciphertext."""
    return canonical_request_hash({
        key: settings.get(key) for key in (*_AI_VIEW_KEYS, "ai_api_key_enc")})


def _check_revision(if_match: str | None, current: str) -> None:
    if if_match is None:
        raise SettingsRevisionRequired({
            "code": "SETTINGS_REVISION_REQUIRED",
            "message": "If-Match revision is required"})
    if if_match.strip().strip('"') != current:
        raise SettingsRevisionConflict({
            "code": "SETTINGS_REVISION_CONFLICT",
            "message": "Settings were changed elsewhere, so your edit was "
                       "not saved. Check the current values and try again."})


# ── Reads ─────────────────────────────────────────────────────────────────────

# The SAFE projection of the stored settings row: a deliberate superset of
# server/desktop/app.py's _BOOTSTRAP_KEYS (all nine are secret-free) plus the
# fields this surface owns — the display name (read from the User ROW, its
# storage truth), the EFFECTIVE rate table (defaults merged under the stored
# manual overrides, exactly what the legacy currency form seeds from) and the
# live-fetch timestamp. Credential-shaped columns (smtp_*, gh_token_enc,
# imap_app_password_enc, ai_api_key_enc, alert_email, gh_repo, imap_*) have
# NO entry here and are dropped BEFORE response-model construction — the
# route model is extra="forbid", so an over-projection fails LOUD, and an
# under-projection can never leak. Allowlist, never denylist.
_SETTINGS_VIEW_KEYS = (
    "default_currency", "monthly_budget", "fun_money", "fun_categories",
    "travel_budget", "travel_categories", "salary_day", "bill_reminder_days",
    "agent_confirm_threshold_eur", "rates_updated_at",
)


def settings_view(user_id: int) -> dict:
    """Read model for GET /settings: the strict allowlist projection plus the
    caller's display name and effective rates. Read-only, no bump."""
    import db as db_module
    from domain.money import DEFAULT_RATES, find_rate, get_rates
    settings = db_module.get_settings(int(user_id)) or {}
    view = {key: settings.get(key) for key in _SETTINGS_VIEW_KEYS}
    view["rates"] = get_rates(settings)
    # The currencies that use a built-in rate. Saving the form stores every
    # rate that it shows, so before the first download a stored rate that is
    # equal to the built-in one is a built-in rate too.
    stored = settings.get("currency_rates")
    if not isinstance(stored, dict) or not settings.get("rates_updated_at"):
        stored = {}
    view["default_rates"] = [
        code for code, rate in DEFAULT_RATES.items()
        if code != "EUR" and view["rates"][code] == rate
        and find_rate(code, stored) is None]
    with db_module.get_session() as session:
        row = (session.query(db_module.User)
               .filter(db_module.User.id == int(user_id)).first())
        view["display_name"] = (str(row.display_name)
                                if row is not None and row.display_name
                                else None)
    view["revision"] = _core_revision(settings, view["display_name"])
    return view


# ── Commands ──────────────────────────────────────────────────────────────────

def _current_display_name(session, user_id: int) -> str:
    import db as db_module
    row = (session.query(db_module.User)
           .filter(db_module.User.id == int(user_id)).first())
    return str(row.display_name or "") if row is not None else ""


def update(user_id: int, *, currency: str | None = None,
           rates: dict | None = None, display_name: str | None = None,
           if_match: str | None = None,
           idempotency_key: str | None = None) -> SettingsOutcome:
    """PATCH /settings: the ONLY editable fields this slice exposes.

    Validation mirrors the legacy Currency form (rates must be positive,
    finite and non-EUR supported codes; the display currency must be a
    supported code) and the legacy Account form (the display name is
    stripped; whitespace-only is rejected — the legacy page silently ignored
    it, the API says so). Identical supplied values are no-ops
    (changed=False, no revision bump, no audit) so a dialog round-trip never
    dirties the revision. ``display_name`` is written through its storage
    truth db.update_user_display_name (User row) — never duplicated into the
    settings JSON."""
    payload = {"currency": currency, "rates": rates,
               "display_name": display_name}

    def _validate() -> dict:
        import db as db_module
        from math import isfinite
        from domain.money import SUPPORTED_CURRENCIES
        with db_module.get_session() as session:
            current = db_module.get_settings(int(user_id), session=session)
            current_name = _current_display_name(session, int(user_id))
        _check_revision(if_match, _core_revision(current, current_name))
        clean: dict = {}
        if currency is not None:
            code = str(currency).strip().upper()
            if code not in SUPPORTED_CURRENCIES:
                raise SettingsRejected({
                    "code": "MUTATION_REJECTED",
                    "message": f"Unsupported currency '{code}'. Choose one "
                               f"of: {', '.join(SUPPORTED_CURRENCIES)}."})
            if code != (current.get("default_currency") or "EUR"):
                clean["default_currency"] = code
        if rates is not None:
            manual: dict[str, float] = {}
            for raw_code, raw_value in dict(rates).items():
                code = str(raw_code).strip().upper()
                if code == "EUR" or code not in SUPPORTED_CURRENCIES:
                    raise SettingsRejected({
                        "code": "MUTATION_REJECTED",
                        "message": f"'{raw_code}' is not an editable rate "
                                   "currency — rates are 1 EUR = X for the "
                                   "supported non-EUR currencies."})
                try:
                    value = float(raw_value)
                except (TypeError, ValueError):
                    raise SettingsRejected({
                        "code": "MUTATION_REJECTED",
                        "message": f"Rate for {code} must be a number."})
                if not isfinite(value) or not value > 0:
                    # legacy guard: "Exchange rates must be positive numbers
                    # greater than zero."
                    raise SettingsRejected({
                        "code": "MUTATION_REJECTED",
                        "message": "Exchange rates must be positive numbers "
                                   "greater than zero. Fix the highlighted "
                                   "rates and save again."})
                manual[code] = value
            if manual != dict(current.get("currency_rates") or {}):
                clean["currency_rates"] = manual
        if display_name is not None:
            name = str(display_name).strip()
            if not name:
                raise SettingsRejected({
                    "code": "MUTATION_REJECTED",
                    "message": "Please enter a display name."})
            if name != current_name:
                clean["display_name"] = name
        return clean

    def _execute(clean: dict) -> SettingsOutcome:
        import db as db_module
        if not clean:
            return SettingsOutcome(changed=False, revision=None,
                                   affected_ids=(),
                                   message="Settings unchanged.")
        settings_updates = {key: value for key, value in clean.items()
                            if key != "display_name"}
        with db_module.get_session() as session:
            # The bump comes first because it takes the write lock: nobody
            # can change the settings between the check and the save.
            revision = db_module.bump_data_revision(int(user_id),
                                                    session=session)
            _check_revision(if_match, _core_revision(
                db_module.get_settings(int(user_id), session=session),
                _current_display_name(session, int(user_id))))
            if settings_updates:
                db_module.save_settings(int(user_id), settings_updates,
                                        session=session)
            if "display_name" in clean:
                db_module.update_user_display_name(
                    int(user_id), clean["display_name"], session=session)
        message = ("Saved — rates updated for every page."
                   if settings_updates else "Name updated!")
        return SettingsOutcome(changed=True, revision=revision,
                               affected_ids=(str(int(user_id)),),
                               message=message)

    return run_idempotent(
        _engine(UPDATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def rates_refresh(user_id: int, *,
                  idempotency_key: str | None = None) -> SettingsOutcome:
    """POST /settings/rates/refresh — the legacy "Refresh rates now" action.

    The fetch failure is an OUTCOME, not an exception: 200 + changed=False +
    RATES_REFRESH_FAILURE_MESSAGE verbatim (decision 7 — never a 5xx), the
    stored rates and rates_updated_at untouched. On success the fresh rates
    are MERGED into the stored manual map (legacy refresh_rates_if_due
    semantics) and rates_updated_at is stamped. Both outcomes are cached, so
    a keyed replay returns the stored result byte-identically instead of
    re-fetching (or re-failing)."""
    payload: dict = {}

    def _execute(_validated) -> SettingsOutcome:
        import db as db_module
        fresh = _fetch_rates()
        if not fresh:
            return SettingsOutcome(
                changed=False, revision=None, affected_ids=(),
                message=RATES_REFRESH_FAILURE_MESSAGE)
        with db_module.get_session() as session:
            # Bump first (write lock), so the merge keeps concurrent edits.
            revision = db_module.bump_data_revision(int(user_id),
                                                    session=session)
            current = dict(db_module.get_settings(int(user_id), session=session)
                           .get("currency_rates") or {})
            current.update(fresh)
            db_module.save_settings(int(user_id), {
                "currency_rates": current,
                "rates_updated_at": datetime.now(timezone.utc),
            }, session=session)
        # legacy success toast wording (the RSD figure the page shows)
        message = (f"Rates refreshed! 1 EUR = "
                   f"{float(current.get('RSD', 0)):,.2f} din")
        return SettingsOutcome(changed=True, revision=revision,
                               affected_ids=(str(int(user_id)),),
                               message=message)

    return run_idempotent(
        _engine(RATES_REFRESH_OPERATION), int(user_id), payload,
        idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


# ── AI assistant (Wave 8-B) — parity target app_pages/settings_ai.py ──────────

# The legacy provider select ("none" | "local" | "api") and the #22 API-family
# select persisted as ai_api_kind.
AI_PROVIDERS = ("none", "local", "api")
AI_API_KINDS = ("openai_compatible", "anthropic", "gemini")

# Field caps (the legacy text inputs are uncapped; the wire bounds them) and
# the legacy number_input bounds for the GPU layers ("GPU layers (-1 = all to
# GPU, 0 = CPU)", min_value=-1, max_value=999).
AI_API_BASE_MAX = 300
AI_API_MODEL_MAX = 200
AI_LOCAL_MODEL_MAX = 500
AI_LOCAL_GPU_MIN, AI_LOCAL_GPU_MAX = -1, 999
# The API key's ONLY cap lives HERE — in the service validator, never at the
# transport — so an oversized key can never land in a pydantic 422 body (the
# value must not ride any error detail). 4096 is generous for every provider.
AI_API_KEY_MAX = 4096

# Legacy wording (app_pages/settings_ai.py): the save toast, the "no provider"
# fallback warning, and the defensive unexpected-failure template.
AI_SAVED_MESSAGE = "AI settings saved."
AI_NEW_KEY_MESSAGE = ("The stored API key belongs to the previous API family "
                      "or address. Enter the API key for the new one.")
TEST_SUMMARY_FALLBACK_MESSAGE = ("No summary generated — check the provider, "
                                 "the model path, or the API key, then try "
                                 "again.")
TEST_SUMMARY_UNEXPECTED_MESSAGE = ("The test summary failed unexpectedly — "
                                   "check the provider, the model path, and "
                                   "the llama.cpp runtime. ({kind}: {reason})")

# The legacy button's exact sample figures (:198-201) — the test-summary
# prompt mirrors the legacy byte for byte.
_TEST_SUMMARY_STATS = {
    "total_eur": 123.45, "prev_week_eur": 98.20,
    "top_categories": ["Groceries (52.10 EUR)", "Transport (18.00 EUR)"],
}

# Domain-separated constant salt for the API-key fingerprint. CONSTANT, not
# server-random: a stored idempotency claim must stay valid across process
# restarts, so the fingerprint of the same key must be stable forever; the
# domain string only separates this digest from every other SHA-256 use in
# the codebase (and from a bare hash of the key itself).
_API_KEY_FINGERPRINT_DOMAIN = "expense-tracker:settings.ai:api-key:v1"


def api_key_fingerprint(raw: str) -> str:
    """A non-reversible fingerprint of the client-supplied API key.

    SHA-256 over the constant domain salt + the key. This is the ONLY trace
    of the key anywhere near the idempotency machinery: it replaces the raw
    value inside the hashed claim payload, so

    * the raw key NEVER enters ``canonical_request_hash``'s input, the
      mutation_idempotency row, the outcome cache, logs, or audit details;
    * different keys → different fingerprints → the same Idempotency-Key
      reused with a DIFFERENT key is a 409 IDEMPOTENCY_KEY_REUSED (a naive
      ``"<set>"`` placeholder would collapse those into one claim and the
      second key would silently replay the first response without ever
      being stored — WRONG);
    * the same key retried hashes identically → byte-identical replay.

    Preimage resistance means the fingerprint does not leak even a short
    key to whoever can read the claims table (they would still need the
    domain salt AND the preimage work per candidate).
    """
    return hashlib.sha256(
        f"{_API_KEY_FINGERPRINT_DOMAIN}:{raw}".encode("utf-8")).hexdigest()


# The non-secret AI projection keys (GET /settings/ai). Deliberately a
# SEPARATE allowlist from _SETTINGS_VIEW_KEYS: the G3 GET /settings contract
# (12 safe bootstrap keys, pinned exact-set in tests/test_desktop_settings.py)
# is untouched — ai_api_key_enc has NO field on ANY read model.
_AI_VIEW_KEYS = ("ai_provider", "ai_api_kind", "ai_api_base", "ai_api_model",
                 "ai_local_model", "ai_local_gpu_layers", "ai_local_context")


def ai_view(user_id: int) -> dict:
    """Read model for GET /settings/ai: the strict NON-SECRET AI projection.

    ``api_key_set`` is True iff ai_api_key_enc exists AND decrypts non-empty
    (crypto.decrypt_str returns "" on a key mismatch) — never the value,
    never a hint of it. The local runtime status composes the SAME
    llm.local_runtime_status the legacy badge renders (Streamlit-free,
    verified), evaluated ONLY for the local provider (the legacy renders the
    badge in that branch alone); llm is imported lazily so the desktop
    server never pays the requests/ai.safety import chain at startup."""
    import db as db_module
    from crypto import decrypt_str
    settings = db_module.get_settings(int(user_id)) or {}
    view = {key: settings.get(key) for key in _AI_VIEW_KEYS}
    view["revision"] = _ai_revision(settings)
    stored_key = settings.get("ai_api_key_enc")
    view["api_key_set"] = bool(stored_key) and bool(decrypt_str(stored_key))
    if str(settings.get("ai_provider") or "none") == "local":
        import llm as llm_module
        ready, diagnostic = llm_module.local_runtime_status(settings)
        view["ai_local_runtime_ready"] = bool(ready)
        view["ai_local_runtime_diagnostic"] = diagnostic or None
    else:
        view["ai_local_runtime_ready"] = None
        view["ai_local_runtime_diagnostic"] = None
    return view


def _reject(message: str) -> SettingsRejected:
    return SettingsRejected({"code": "MUTATION_REJECTED", "message": message})


def api_server(settings: dict) -> tuple[str, str]:
    """(scheme, host) that receives the API key with these settings."""
    from urllib.parse import urlsplit

    from ai.providers.base import resolve_endpoint
    base, _ = resolve_endpoint(settings.get("ai_api_kind") or "openai_compatible",
                               settings.get("ai_api_base"), None)
    try:
        parts = urlsplit(base)
    except ValueError:  # not a valid address
        return "", base
    return parts.scheme, parts.netloc


def ai_update(user_id: int, *, ai_provider: str | None = None,
              ai_api_kind: str | None = None, ai_api_base: str | None = None,
              ai_api_model: str | None = None,
              ai_local_model: str | None = None,
              ai_local_gpu_layers: int | None = None,
              ai_local_context: int | None = None,
              ai_api_key: str | None = None,
              if_match: str | None = None,
              idempotency_key: str | None = None) -> SettingsOutcome:
    """PATCH /settings/ai — the legacy AI-assistant save.

    The claim payload replaces the raw key with
    ``"<set:<api_key_fingerprint(raw)>>"`` (or ``"<keep>"`` when blank/
    absent) — see the module docstring for the full key-hash design and why
    different keys MUST conflict on a reused Idempotency-Key. ``validate``
    runs pre-claim and is the only place the raw key exists: it re-checks
    every transport guard (enums, caps, GPU bounds) with typed
    MUTATION_REJECTED rejections and encrypts the key immediately
    (crypto.encrypt_str — never stored, hashed, logged, or audited raw).
    Blank/absent key = keep the stored key (legacy has no clear affordance).
    Identical supplied values are no-ops (changed=False, no revision bump)
    like settings.update; the revision bump rides the write flow (legacy
    q.bump_db_version parity)."""
    if ai_api_key:
        try:
            ai_api_key.encode("utf-8")
        except UnicodeEncodeError:  # a lone surrogate
            raise _reject("The API key contains an invalid character.") from None
    payload = {
        "ai_provider": ai_provider, "ai_api_kind": ai_api_kind,
        "ai_api_base": ai_api_base, "ai_api_model": ai_api_model,
        "ai_local_model": ai_local_model,
        "ai_local_gpu_layers": ai_local_gpu_layers,
        "ai_local_context": ai_local_context,
        # NEVER the raw key — the placeholder + non-reversible fingerprint.
        "ai_api_key": ("<set:" + api_key_fingerprint(ai_api_key) + ">"
                       if ai_api_key else "<keep>"),
    }

    def _validate() -> dict:
        import db as db_module
        current = db_module.get_settings(int(user_id)) or {}
        _check_revision(if_match, _ai_revision(current))
        clean: dict = {}
        if ai_provider is not None:
            provider = str(ai_provider).strip()
            if provider not in AI_PROVIDERS:
                raise _reject(
                    f"Unsupported AI provider '{provider}'. Choose one of: "
                    f"{', '.join(AI_PROVIDERS)}.")
            if provider != (current.get("ai_provider") or "none"):
                clean["ai_provider"] = provider
        if ai_api_kind is not None:
            kind = str(ai_api_kind).strip()
            if kind not in AI_API_KINDS:
                raise _reject(
                    f"Unsupported API family '{kind}'. Choose one of: "
                    f"{', '.join(AI_API_KINDS)}.")
            if kind != (current.get("ai_api_kind") or ""):
                clean["ai_api_kind"] = kind
                # The stored key belongs to the previous family's provider.
                if (kind != (current.get("ai_api_kind") or "openai_compatible")
                        and current.get("ai_api_key_enc") and not ai_api_key):
                    raise _reject(AI_NEW_KEY_MESSAGE)
        if ai_api_base is not None:
            base = str(ai_api_base).strip()
            if len(base) > AI_API_BASE_MAX:
                raise _reject("The API base URL is too long.")
            if base != (current.get("ai_api_base") or ""):
                clean["ai_api_base"] = base
                # The stored key must not go to another server.
                if (current.get("ai_api_key_enc") and not ai_api_key
                        and api_server({**current, **clean})
                        != api_server(current)):
                    raise _reject(AI_NEW_KEY_MESSAGE)
        if ai_api_model is not None:
            model = str(ai_api_model).strip()
            if len(model) > AI_API_MODEL_MAX:
                raise _reject("The model name is too long.")
            if model != (current.get("ai_api_model") or ""):
                clean["ai_api_model"] = model
        if ai_local_model is not None:
            path = str(ai_local_model).strip()
            if len(path) > AI_LOCAL_MODEL_MAX:
                raise _reject("The GGUF model file path is too long.")
            if path != (current.get("ai_local_model") or ""):
                clean["ai_local_model"] = path
        if ai_local_gpu_layers is not None:
            layers = int(ai_local_gpu_layers)
            if not AI_LOCAL_GPU_MIN <= layers <= AI_LOCAL_GPU_MAX:
                raise _reject(
                    f"GPU layers must be between {AI_LOCAL_GPU_MIN} and "
                    f"{AI_LOCAL_GPU_MAX}.")
            if layers != current.get("ai_local_gpu_layers"):
                clean["ai_local_gpu_layers"] = layers
        if ai_local_context is not None:
            from llm import LOCAL_CONTEXT_SIZES
            if ai_local_context not in LOCAL_CONTEXT_SIZES:
                raise _reject("The context size must be one of: "
                              f"{', '.join(map(str, LOCAL_CONTEXT_SIZES))}.")
            if ai_local_context != current.get("ai_local_context"):
                clean["ai_local_context"] = ai_local_context
        if ai_api_key:
            raw_key = str(ai_api_key)
            if len(raw_key) > AI_API_KEY_MAX:
                # the value NEVER rides the message
                raise _reject("The API key is too long.")
            # Fernet is non-deterministic: a provided key is always a write.
            from crypto import encrypt_str
            clean["ai_api_key_enc"] = encrypt_str(raw_key)
        return clean

    def _execute(clean: dict) -> SettingsOutcome:
        import db as db_module
        if not clean:
            return SettingsOutcome(changed=False, revision=None,
                                   affected_ids=(),
                                   message="Settings unchanged.")
        with db_module.get_session() as session:
            # Bump first (write lock), then check and save — see update().
            revision = db_module.bump_data_revision(int(user_id),
                                                    session=session)
            _check_revision(if_match, _ai_revision(
                db_module.get_settings(int(user_id), session=session)))
            db_module.save_settings(int(user_id), clean, session=session)
        return SettingsOutcome(changed=True, revision=revision,
                               affected_ids=(str(int(user_id)),),
                               message=AI_SAVED_MESSAGE)

    return run_idempotent(
        _engine(AI_UPDATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def _decode_ai_summary(raw) -> "AiTestSummaryOutcome":
    """Decoder for the cached test-summary result: the shared
    ``{"changed", "revision", "affected_ids"}`` base (validated by the
    engine's decoder, always changed=False/revision=None here — nothing
    durable is written) plus the settings-specific ``ok`` / ``summary`` /
    ``message`` strings; anything malformed is UNKNOWN."""
    base = _engine(AI_TEST_SUMMARY_OPERATION).decode_stored(raw)
    ok = raw.get("ok")
    summary = raw.get("summary")
    message = raw.get("message")
    if not isinstance(ok, bool) \
            or (summary is not None and not isinstance(summary, str)) \
            or (message is not None and not isinstance(message, str)):
        raise SettingsIdempotencyUnknownOutcome(dict(_UNKNOWN_DETAIL))
    return AiTestSummaryOutcome(changed=base.changed, revision=base.revision,
                                affected_ids=base.affected_ids, ok=ok,
                                summary=summary, message=message)


@dataclass(frozen=True)
class AiTestSummaryOutcome:
    """The test-summary result (detached / replayable). ``changed`` is always
    False and ``revision`` always None — the action writes nothing durable;
    the fields exist so the cached payload satisfies the shared engine
    shape."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    ok: bool
    summary: str | None
    message: str | None


def test_summary(user_id: int, *,
                 idempotency_key: str | None = None) -> AiTestSummaryOutcome:
    """POST /settings/ai/test-summary — the legacy "Test summary" button.

    Runs llm.generate_summary against the SAVED AI settings with the legacy's
    exact sample figures; composes the legacy outcome exactly:

    * text returned            → ok=True, summary=<text>;
    * None + a diagnostic      → ok=False, message=diagnostic (the legacy
      renders ``local_diagnostic() or <fallback>`` verbatim);
    * None, no diagnostic      → ok=False, message=TEST_SUMMARY_FALLBACK_
      MESSAGE (the legacy's exact "nothing generated" warning);
    * generate_summary RAISES  → ok=False, message=the legacy defensive
      template (never a 5xx — the legacy keeps the page alive too).

    The payload is empty ({}): the operation is pinned by the operation scope
    + Idempotency-Key alone, and the outcome (including a real provider
    reply) is cached, so a keyed retry replays byte-identically WITHOUT a
    second LLM call. No setting is read into any log here."""
    payload: dict = {}

    def _execute(_validated) -> AiTestSummaryOutcome:
        import db as db_module
        settings = dict(db_module.get_settings(int(user_id)) or {})
        import llm as llm_module
        try:
            out = llm_module.generate_summary(_TEST_SUMMARY_STATS, settings)
        except Exception as exc:  # pragma: no cover - defensive (legacy too)
            return AiTestSummaryOutcome(
                changed=False, revision=None, affected_ids=(), ok=False,
                summary=None,
                message=TEST_SUMMARY_UNEXPECTED_MESSAGE.format(
                    kind=type(exc).__name__, reason=exc))
        if out:
            return AiTestSummaryOutcome(changed=False, revision=None,
                                        affected_ids=(), ok=True,
                                        summary=str(out), message=None)
        diagnostic = llm_module.local_diagnostic()
        return AiTestSummaryOutcome(
            changed=False, revision=None, affected_ids=(), ok=False,
            summary=None,
            message=diagnostic or TEST_SUMMARY_FALLBACK_MESSAGE)

    def _outcome_and_cache(result: AiTestSummaryOutcome
                           ) -> tuple[AiTestSummaryOutcome, dict]:
        return result, {"changed": result.changed, "revision": result.revision,
                        "affected_ids": list(result.affected_ids),
                        "ok": result.ok, "summary": result.summary,
                        "message": result.message}

    return run_idempotent(
        _engine(AI_TEST_SUMMARY_OPERATION), int(user_id), payload,
        idempotency_key,
        execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_ai_summary,
        on_error=_map_delegate_error,
    )
