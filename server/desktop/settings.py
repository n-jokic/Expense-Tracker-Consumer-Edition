"""Settings for the native desktop client (Wave 5G-G3, extended Wave 8-B):
a STRICT allowlist read of the safe settings keys plus the legacy-parity
editable core — display name, display currency and the manual rate table
(PATCH /settings), the "Refresh rates now" action
(POST /settings/rates/refresh) and, since Wave 8-B, the AI-assistant
surface (GET/PATCH /settings/ai, POST /settings/ai/test-summary) mirroring
app_pages/settings_ai.py.

The GET response model is extra="forbid" and carries ONLY safe keys: the
deliberate superset of app.py's _BOOTSTRAP_KEYS safe entries plus this
slice's fields (display_name from the User row, the effective rate table,
rates_updated_at). Credential-shaped storage (smtp_*, gh_token_enc,
imap_app_password_enc, ai_api_key_enc, alert_email, gh_repo, imap_*) has NO
field in the model — a stored secret cannot appear on the wire, and an
over-projection fails LOUD at model construction instead of being silently
dropped (allowlist, never denylist).

The Wave 8-B AI projection is its OWN strict allowlist model
(AiSettingsView, extra="forbid"): the non-secret AI settings, the local
runtime status and the boolean api_key_set — the stored ciphertext
ai_api_key_enc has NO field there either. GET /settings stays at its pinned
13-key shape (the G3 contract, pinned exact-set in
tests/test_desktop_settings.py). The PATCH body accepts the write-only
``ai_api_key`` ONCE — it travels to the service, which encrypts it
immediately; the transport deliberately sets NO length cap on that one
field so an oversized key is rejected by the SERVICE (which never echoes
the value) instead of landing in a pydantic 422 body.

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key and delegate
to services/settings_commands.py, which owns the ENTIRE durable idempotency
lifecycle (claim-first, replay, release-on-failure) — this module holds no
sessions and no ORM references, mirroring server/desktop/household.py
conventions. Both GETs return a ``revision``; both PATCHes require it as
If-Match (428 without it, 409 SETTINGS_REVISION_CONFLICT when stale).
Free-text bodies carry max_length caps (#46 lesson); a failed rate refresh
is a 200 with changed=false and the exact legacy message — never a 5xx (decision 7).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from domain.errors import error_responses as _error_responses
from services import settings_commands
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
# Settings mutations add 400 (IDEMPOTENCY_KEY_INVALID) and 409 (key reuse /
# unknown outcome) to the read set; 403 is the CSRF guard. The PATCHes add
# the revision check: 428 when If-Match is missing, 409 when it is stale.
_SETTINGS_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 500)
_SETTINGS_PATCH_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 428, 500)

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
    # The currencies whose effective rate is the built-in one.
    default_rates: list[str]
    revision: str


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


# ── Wave 8-B: the AI-assistant surface (app_pages/settings_ai.py) ─────────────

class AiSettingsView(BaseModel):
    """GET /settings/ai — the STRICT NON-SECRET AI projection
    (extra="forbid"): the stored AI settings, the local runtime status
    (llm.local_runtime_status, evaluated only for the local provider — the
    legacy renders the badge in that branch alone) and the boolean
    ``api_key_set``. The stored ciphertext ai_api_key_enc has NO field here:
    a secret can never reach the wire, and an over-projection fails LOUD."""

    model_config = ConfigDict(extra="forbid")

    # kind/base/model/local_model carry no read caps (read-serves-stored,
    # the audit_log/travel/ml precedent): the legacy text_inputs are
    # uncapped, so a stored value longer than any cap would 500 the whole
    # GET instead of serving what is stored.
    ai_provider: str | None = Field(default=None, max_length=12)
    ai_api_kind: str | None = None
    ai_api_base: str | None = None
    ai_api_model: str | None = None
    ai_local_model: str | None = None
    ai_local_gpu_layers: int | None = None
    ai_local_context: int | None = None
    api_key_set: bool = False
    ai_local_runtime_ready: bool | None = None
    ai_local_runtime_diagnostic: str | None = None
    revision: str


class AiSettingsUpdateRequest(BaseModel):
    """PATCH /settings/ai body — the legacy AI save as data. Provider and API
    family are Literal enums (the legacy selects); the free-text fields are
    capped like every settings body (#46). ``ai_api_key`` is WRITE-ONLY and
    deliberately UNCAPPED at the transport: the value must never land in a
    pydantic 422 body, so length is the service's typed MUTATION_REJECTED
    (value-free) guard. Blank/absent = keep the stored key (the legacy form
    has no clear affordance)."""

    model_config = ConfigDict(extra="forbid")

    ai_provider: Literal["none", "local", "api"] | None = None
    ai_api_kind: Literal["openai_compatible", "anthropic", "gemini"] | None = None
    ai_api_base: Annotated[str | None, StringConstraints(
        strip_whitespace=True, max_length=300)] = None
    ai_api_model: Annotated[str | None, StringConstraints(
        strip_whitespace=True, max_length=200)] = None
    ai_local_model: Annotated[str | None, StringConstraints(
        strip_whitespace=True, max_length=500)] = None
    ai_local_gpu_layers: Annotated[int | None, Field(
        ge=-1, le=999)] = None
    ai_local_context: Literal[2048, 4096, 8192, 16384, 32768] | None = None
    ai_api_key: str | None = None


class AiTestSummaryRequest(BaseModel):
    """Empty marker body for the test-summary action ({}): it runs against
    the SAVED AI settings — no parameters (the legacy button's draft merge
    is a form artifact; the desktop client saves first, then tests)."""

    model_config = ConfigDict(extra="forbid")


class AiTestSummaryResponse(BaseModel):
    """The legacy "Test summary" outcome: ok=True with the provider's
    summary, or ok=False with the exact legacy failure composition
    (llm.local_diagnostic() or the "No summary generated — …" warning)."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    summary: str | None = None
    message: str | None = None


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
                  responses=_SETTINGS_PATCH_ERROR_RESPONSES,
                  tags=["settings"])
    def update_settings(
        body: SettingsUpdateRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = settings_commands.update(
                int(user["user_id"]), currency=body.currency,
                rates=body.rates, display_name=body.display_name,
                if_match=if_match,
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

    # ── Wave 8-B: the AI assistant (THE SECRETS SURFACE) ─────────────────────
    # Thin handlers, household/ml conventions: the service owns the ENTIRE
    # idempotency lifecycle, validation and the encrypt-on-arrival key path.

    @router.get("/settings/ai", response_model=AiSettingsView,
                responses=_ERROR_RESPONSES, tags=["settings"])
    def ai_settings(user: dict[str, Any] = Depends(current_user)
                    ) -> AiSettingsView:
        view = settings_commands.ai_view(int(user["user_id"]))
        # STRICT ALLOWLIST: model_validate re-raises on ANY key outside the
        # model (extra="forbid") — a leak fails loud, never serialized.
        return AiSettingsView.model_validate(view)

    @router.patch("/settings/ai", response_model=MutationResponse,
                  responses=_SETTINGS_PATCH_ERROR_RESPONSES,
                  tags=["settings"])
    def update_ai_settings(
        body: AiSettingsUpdateRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MutationResponse:
        try:
            outcome = settings_commands.ai_update(
                int(user["user_id"]),
                ai_provider=body.ai_provider, ai_api_kind=body.ai_api_kind,
                ai_api_base=body.ai_api_base, ai_api_model=body.ai_api_model,
                ai_local_model=body.ai_local_model,
                ai_local_gpu_layers=body.ai_local_gpu_layers,
                ai_local_context=body.ai_local_context,
                ai_api_key=body.ai_api_key, if_match=if_match,
                idempotency_key=idempotency_key)
        except settings_commands.SettingsCommandError as exc:
            raise _settings_error(exc) from exc
        return _mutation_response(outcome)

    @router.post("/settings/ai/test-summary",
                 response_model=AiTestSummaryResponse,
                 responses=_SETTINGS_MUTATION_ERROR_RESPONSES,
                 tags=["settings"])
    def test_ai_summary(
        body: AiTestSummaryRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> AiTestSummaryResponse:
        try:
            outcome = settings_commands.test_summary(
                int(user["user_id"]), idempotency_key=idempotency_key)
        except settings_commands.SettingsCommandError as exc:
            raise _settings_error(exc) from exc
        return AiTestSummaryResponse(ok=bool(outcome.ok),
                                     summary=outcome.summary,
                                     message=outcome.message)

    api.include_router(router)
