"""ML-model management for the native desktop client (Wave 8-A): the legacy
Settings "ML" tab (app_pages/settings.py tab_ml) as a read endpoint plus the
three lifecycle mutations (activate / deactivate / discard).

GET /ml/models is the tab's data assembly as a STRICT allowlist
(extra="forbid"): per-name groups with the ACTIVE row, the CANDIDATE, the
tab's verbatim candidate-status strings, the version history, the
ml_status_line composition and the labelled-expense count. Artifact paths
and hashes have NO field in the model — server filesystem details are not
wire data, and extra="forbid" makes an accidental over-projection fail loud
(allowlist, never denylist).

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key and delegate
to services/ml_commands.py, which owns the ENTIRE durable idempotency
lifecycle (claim-first, replay, release-on-failure) — this module holds no
sessions and no ORM references, mirroring server/desktop/household.py
conventions. Ids travel in paths only (the ml_models ROW id); the bodies are
the empty marker ({}); the revision the client read travels in If-Match (the
dashboard convention). ML transitions carry no undo token (the legacy page has
none). In the response, revision is the model lifecycle revision, not the data
revision, and version is the affected model version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from domain.errors import error_responses as _error_responses
from services import ml_commands
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse, RowId

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
# ML mutations add 400 (IDEMPOTENCY_KEY_INVALID), 403 (the CSRF guard) and
# 409 (key reuse / unknown outcome / stale revision / MODEL_STATE_CONFLICT)
# and 428 (missing If-Match) to the read set.
_ML_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 428, 500)

# MutationResponse.affected_ids caps the WIRE list at 10; ML commands touch
# at most one id, but the cap stays deterministic for safety.
_MUTATION_IDS_CAP = 10  # == MutationResponse.affected_ids max_length


class MlModelVersion(BaseModel):
    """One evaluated ml_models row. Deliberately NO artifact_path /
    artifact_sha256: server filesystem details never reach the wire."""

    model_config = ConfigDict(extra="forbid")

    id: int
    name: str = Field(max_length=80)
    version: int
    trained_rows: int
    trained_at: datetime
    dataset_fingerprint: str = Field(max_length=128)
    metrics: dict[str, float] = Field(default_factory=dict)
    is_active: bool
    revision: int


class MlModelGroup(BaseModel):
    """The legacy tab's per-name assembly: the ACTIVE row (None = keyword
    rules), whether the data changed since the active training (the tab's
    "your data changed since training" badge), the CANDIDATE awaiting review
    with its verbatim status string, and the full version history
    (oldest→newest — the tab's version-history select order)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=80)
    active: MlModelVersion | None = None
    active_stale: bool = False
    candidate: MlModelVersion | None = None
    candidate_status: str | None = None
    # No list cap (read-serves-stored, the audit_log/travel precedent): rows
    # accumulate per fingerprint change and storage prunes only artifact-
    # carrying ones, so a count cap would eventually 500 the whole read.
    versions: list[MlModelVersion] = Field(default_factory=list)


class MlModelsResponse(BaseModel):
    """GET /ml/models. status_line mirrors forecasting.ml_status_line from
    the same inputs the legacy tab feeds it (active expense_categorizer
    version + labelled count); labelled_count is the #23 rows-with-category
    count. active_model_id is the wire id of the active row (None = no ML)."""

    model_config = ConfigDict(extra="forbid")

    # models uncapped too — group count tracks distinct model names in
    # storage; same read-serves-stored rule as versions.
    models: list[MlModelGroup] = Field(default_factory=list)
    active_model_id: int | None = None
    status_line: str = Field(max_length=300)
    labelled_count: int = Field(ge=0)


class MlActionRequest(BaseModel):
    """Empty marker body for the activate / deactivate / discard actions
    ({}): ids travel in the path (5D conventions)."""

    model_config = ConfigDict(extra="forbid")


class MlMutationResponse(MutationResponse):
    version: int | None = None


def _ml_error(exc: ml_commands.MlCommandError) -> HTTPException:
    """Map typed ML rejections onto the project error envelope."""
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _mutation_response(outcome: ml_commands.MlOutcome) -> MlMutationResponse:
    return MlMutationResponse(
        changed=bool(outcome.changed),
        revision=outcome.revision,
        affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
        message=outcome.message,
        version=outcome.version,
    )


def register_ml_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so read-only bare-app tests can keep the
    # two-argument registration; app.py passes the real CSRF guard for the
    # mutating ML routes below (household.py convention).
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/ml/models", response_model=MlModelsResponse,
                responses=_ERROR_RESPONSES, tags=["ml"])
    def ml_models(user: dict[str, Any] = Depends(current_user)
                  ) -> MlModelsResponse:
        view = ml_commands.ml_view(int(user["user_id"]))
        # STRICT ALLOWLIST: model_validate re-raises on ANY key outside the
        # model (extra="forbid") — a leak fails loud, never serialized.
        return MlModelsResponse.model_validate(view)

    # ── Wave 8-A mutations ───────────────────────────────────────────────────
    # Thin handlers: the service owns the ENTIRE idempotency lifecycle
    # (claim-first, default release-on-error, 5E-0b post-commit latch) and
    # every durable write goes through the audited db delegates.

    @router.post("/ml/models/{model_id}/activate",
                 response_model=MlMutationResponse,
                 responses=_ML_MUTATION_ERROR_RESPONSES, tags=["ml"])
    def activate_model(
        model_id: RowId,
        body: MlActionRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MlMutationResponse:
        try:
            outcome = ml_commands.activate(
                int(user["user_id"]), model_id=model_id, if_match=if_match,
                idempotency_key=idempotency_key)
        except ml_commands.MlCommandError as exc:
            raise _ml_error(exc) from exc
        return _mutation_response(outcome)

    @router.post("/ml/models/{model_id}/deactivate",
                 response_model=MlMutationResponse,
                 responses=_ML_MUTATION_ERROR_RESPONSES, tags=["ml"])
    def deactivate_model(
        model_id: RowId,
        body: MlActionRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MlMutationResponse:
        try:
            outcome = ml_commands.deactivate(
                int(user["user_id"]), model_id=model_id, if_match=if_match,
                idempotency_key=idempotency_key)
        except ml_commands.MlCommandError as exc:
            raise _ml_error(exc) from exc
        return _mutation_response(outcome)

    @router.post("/ml/models/{model_id}/discard",
                 response_model=MlMutationResponse,
                 responses=_ML_MUTATION_ERROR_RESPONSES, tags=["ml"])
    def discard_model(
        model_id: RowId,
        body: MlActionRequest,
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> MlMutationResponse:
        try:
            outcome = ml_commands.discard(
                int(user["user_id"]), model_id=model_id, if_match=if_match,
                idempotency_key=idempotency_key)
        except ml_commands.MlCommandError as exc:
            raise _ml_error(exc) from exc
        return _mutation_response(outcome)

    api.include_router(router)
