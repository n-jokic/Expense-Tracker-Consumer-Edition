"""Settings for the native desktop client (Wave 5G-G3, minimal): a STRICT
allowlist read of the safe settings keys plus the legacy-parity editable
core — display name, display currency and the manual rate table
(PATCH /settings) and the "Refresh rates now" action
(POST /settings/rates/refresh).

The GET response model is extra="forbid" and carries ONLY safe keys: the
deliberate superset of app.py's _BOOTSTRAP_KEYS safe entries plus this
slice's fields (display_name from the User row, the effective rate table,
rates_updated_at). Credential-shaped storage (smtp_*, gh_token_enc,
imap_app_password_enc, ai_api_key_enc, alert_email, gh_repo, imap_*) has NO
field in the model — a stored secret cannot appear on the wire, and an
over-projection fails LOUD at model construction instead of being silently
dropped (allowlist, never denylist).

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key and delegate
to services/settings_commands.py, which owns the ENTIRE durable idempotency
lifecycle (claim-first, replay, release-on-failure) — this module holds no
sessions and no ORM references, mirroring server/desktop/household.py
conventions. Revision is bumped server-side inside the wrapper's write
flow; settings carry no client-CAS revision parameter. Free-text bodies
carry max_length caps (#46 lesson); a failed rate refresh is a 200 with
changed=false and the exact legacy message — never a 5xx (decision 7).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from domain.errors import error_responses as _error_responses
from services import settings_commands
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
# Settings mutations add 400 (IDEMPOTENCY_KEY_INVALID) and 409 (key reuse /
# unknown outcome) to the read set; 403 is the CSRF guard.
_SETTINGS_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 500)

# MutationResponse.affected_ids caps the WIRE list at 10; settings commands
# touch at most the actor's own row, but the cap stays deterministic.
_MUTATION_IDS_CAP = 10  # == MutationResponse.affected_ids max_length

_CURRENCY_TOKEN = Annotated[str, StringConstraints(
    strip_whitespace=True, to_upper=True, min_length=1, max_length=12)]
_NAME_TOKEN = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=160)]
_RATE_CODE_TOKEN = Annotated[str, StringConstraints(
    strip_whitespace=True, to_upper=True, min_length=1, max_length=12)]
# Legacy form guard: "Exchange rates must be positive numbers greater than
# zero." — non-finite floats are rejected at the transport, never hashed.
_RATE_VALUE = Annotated[float, Field(gt=0.0, allow_inf_nan=False)]


class SettingsResponse(BaseModel):
    """The STRICT GET allowlist. Deliberate superset of app.py's
    _BOOTSTRAP_KEYS safe entries + this slice's fields. Every credential-
    shaped settings column is absent BY CONSTRUCTION (extra="forbid" also
    rejects any accidental over-projection with a loud ValidationError)."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    default_currency: str | None = Field(default=None, max_length=12)
    monthly_budget: float | None = None
    fun_money: float | None = None
    fun_categories: list[str] | None = None
    travel_budget: float | None = None
    travel_categories: list[str] | None = None
    salary_day: int | None = None
    bill_reminder_days: int | None = None
    agent_confirm_threshold_eur: float | None = None
    # Effective rates (defaults merged under the stored manual overrides,
    # 1 EUR = X) — what the legacy currency form seeds its editor from.
    rates: dict[str, float] = Field(default_factory=dict)
    rates_updated_at: datetime | None = None


class SettingsUpdateRequest(BaseModel):
    """PATCH body: ONLY display_name / currency / rates. Everything else the
    legacy Settings page edits (password, account, SMTP/GitHub/IMAP/AI
    credentials, budgets, categories, sync, ML) is out of scope this slice
    and rejected via extra="forbid" (422 VALIDATION_ERROR)."""

    model_config = ConfigDict(extra="forbid")

    currency: _CURRENCY_TOKEN | None = None
    rates: dict[_RATE_CODE_TOKEN, _RATE_VALUE] | None = None
    display_name: _NAME_TOKEN | None = None


class SettingsActionRequest(BaseModel):
    """Empty marker body for the rates-refresh action ({}): no parameters —
    the legacy button takes none (5D conventions)."""

    model_config = ConfigDict(extra="forbid")


def _settings_error(
        exc: settings_commands.SettingsCommandError) -> HTTPException:
    """Map typed settings rejections onto the project error envelope."""
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _mutation_response(
        outcome: settings_commands.SettingsOutcome) -> MutationResponse:
    return MutationResponse(
        changed=bool(outcome.changed),
        revision=outcome.revision,
        affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
        message=outcome.message,
    )


def register_settings_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so read-only bare-app tests can keep the
    # two-argument registration; app.py passes the real CSRF guard for the
    # mutating settings routes below (household.py convention).
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/settings", response_model=SettingsResponse,
                responses=_ERROR_RESPONSES, tags=["settings"])
    def settings(user: dict[str, Any] = Depends(current_user)
                 ) -> SettingsResponse:
        view = settings_commands.settings_view(int(user["user_id"]))
        # STRICT ALLOWLIST: model_validate re-raises on ANY key outside the
        # model (extra="forbid") — a leak fails loud, never serialized.
        return SettingsResponse.model_validate(view)

    @router.patch("/settings", response_model=MutationResponse,
                  responses=_SETTINGS_MUTATION_ERROR_RESPONSES,
                  tags=["settings"])
    def update_settings(
        body: SettingsUpdateRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = settings_commands.update(
                int(user["user_id"]), currency=body.currency,
                rates=body.rates, display_name=body.display_name,
                idempotency_key=idempotency_key)
        except settings_commands.SettingsCommandError as exc:
            raise _settings_error(exc) from exc
        return _mutation_response(outcome)

    @router.post("/settings/rates/refresh", response_model=MutationResponse,
                 responses=_SETTINGS_MUTATION_ERROR_RESPONSES,
                 tags=["settings"])
    def refresh_rates(
        body: SettingsActionRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = settings_commands.rates_refresh(
                int(user["user_id"]), idempotency_key=idempotency_key)
        except settings_commands.SettingsCommandError as exc:
            raise _settings_error(exc) from exc
        return _mutation_response(outcome)

    api.include_router(router)
