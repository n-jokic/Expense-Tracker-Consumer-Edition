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
(the retry replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME). The revision bump
rides the wrapper's write flow (server-side, db.bump_data_revision — the
legacy page bumps the same counter after its settings/display-name saves
via q.bump_db_version); settings carry NO client-CAS revision parameter, so
no optimistic-concurrency check exists on this surface (reported, not
invented).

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

queries.save_settings is Streamlit-coupled (session snapshot + global cache
bump) and is deliberately NOT used; the delegates here build on
db.save_settings directly. The live fetch goes through the LEGACY fetcher
(rates.fetch_live_rates — Frankfurter primary, open.er-api fallback,
offline-safe None) via a deferred import so the desktop server never pays
the Streamlit-coupled module import at startup; tests monkeypatch
rates.urllib.request.urlopen (the tests/test_rates.py convention).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring household_commands' scopes).
UPDATE_OPERATION = "settings.update"
RATES_REFRESH_OPERATION = "settings.rates_refresh"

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

    Deferred import: rates.py (and the queries module it imports) is
    Streamlit-coupled at module level — the desktop server must not pay that
    import at startup, only when a refresh actually runs. Returns
    ``{code: rate}`` or None when nothing usable was retrieved (offline)."""
    from rates import fetch_live_rates
    return fetch_live_rates()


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
    from domain.money import get_rates
    settings = db_module.get_settings(int(user_id)) or {}
    view = {key: settings.get(key) for key in _SETTINGS_VIEW_KEYS}
    view["rates"] = get_rates(settings)
    with db_module.get_session() as session:
        row = (session.query(db_module.User)
               .filter(db_module.User.id == int(user_id)).first())
        view["display_name"] = (str(row.display_name)
                                if row is not None and row.display_name
                                else None)
    return view


# ── Commands ──────────────────────────────────────────────────────────────────

def _current_display_name(user_id: int) -> str:
    import db as db_module
    with db_module.get_session() as session:
        row = (session.query(db_module.User)
               .filter(db_module.User.id == int(user_id)).first())
        return str(row.display_name or "") if row is not None else ""


def update(user_id: int, *, currency: str | None = None,
           rates: dict | None = None, display_name: str | None = None,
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
        current = db_module.get_settings(int(user_id)) or {}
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
            if name != _current_display_name(int(user_id)):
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
        if settings_updates:
            db_module.save_settings(int(user_id), settings_updates)
        if "display_name" in clean:
            db_module.update_user_display_name(int(user_id),
                                               clean["display_name"])
        # The revision bump rides the wrapper's write flow (legacy
        # q.bump_db_version parity: household member caches invalidate too).
        revision = db_module.bump_data_revision(int(user_id))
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
        current = dict((db_module.get_settings(int(user_id)) or {})
                       .get("currency_rates") or {})
        current.update(fresh)
        db_module.save_settings(int(user_id), {
            "currency_rates": current,
            "rates_updated_at": datetime.now(timezone.utc),
        })
        revision = db_module.bump_data_revision(int(user_id))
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
