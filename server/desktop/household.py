"""Household membership for the native desktop client: the read-only
household view (Wave 5G-G2 decision 3 enrichment: owner_id, invite_code and
the household's merged share prefs are visible to members — legacy parity,
app_pages/household.py always shows the code) plus the G2 mutations
(create, join by invite code, leave, owner-only kick, share-prefs update,
invite regeneration).

Mutations are CSRF-guarded, accept an OPTIONAL Idempotency-Key and delegate
to services/household_commands.py, which owns the ENTIRE durable idempotency
lifecycle (claim-first, replay, release-on-failure) — this module holds no
sessions and no ORM references, mirroring server/desktop/plan.py
conventions. Ids travel in paths only; free-text bodies carry max_length
caps (#46 lesson).
"""

from __future__ import annotations

from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from domain.errors import error_responses as _error_responses
from services import household_commands
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse, RowId

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}
# Household mutations add 400 (IDEMPOTENCY_KEY_INVALID) and 409
# (key reuse / unknown outcome / ALREADY_IN_HOUSEHOLD) to the read set.
_HOUSEHOLD_MUTATION_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 500)

# MutationResponse.affected_ids caps the WIRE list at 10; household commands
# touch at most one id, but the cap stays deterministic for safety.
_MUTATION_IDS_CAP = 10  # == MutationResponse.affected_ids max_length


class HouseholdMemberResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    display_name: str = Field(max_length=160)


class CategorySpending(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    amount_eur: float


class MemberSpending(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_id: int
    amount_eur: float


class HouseholdDataResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str = Field(max_length=160)
    membership_revision: int = Field(ge=0)
    owner_id: int | None = None
    # 5G-G2 decision 3: the invite code is visible to ALL members (legacy
    # parity — the legacy page always renders it so members can re-share it).
    invite_code: str | None = None
    # Household-level merged share config (share prefs are owner-only and
    # household-wide, NOT per-member — db.save_share_prefs semantics).
    share_prefs: dict[str, str] = Field(default_factory=dict)
    members: list[HouseholdMemberResponse] = Field(max_length=100)
    # All expenses of the current members, as on the legacy page.
    spending_by_category: list[CategorySpending]
    spending_by_member: list[MemberSpending]


class HouseholdResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    household: HouseholdDataResponse | None = None


class HouseholdMutationResponse(MutationResponse):
    """MutationResponse + invite_code (5G-G2 decision 4): populated where
    the operation makes the code relevant (create / join / regenerate),
    None elsewhere."""

    invite_code: str | None = None


class HouseholdCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Legacy form: whitespace-only names are the service's legacy guard
    # ("Please enter a household name."); the cap is transport-only (#46).
    name: str = Field(min_length=1, max_length=120)


class HouseholdJoinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Invite codes are 8 chars (A-Z0-9); 32 is a generous transport cap.
    invite_code: str = Field(min_length=1, max_length=32)


_PREFERENCE_TOKEN = Annotated[str, StringConstraints(max_length=40)]


class HouseholdSharePrefsRequest(BaseModel):
    """Partial area→level map (the legacy page sends only CHANGED areas).
    Levels are NOT transport-restricted so the delegate's exact
    "Invalid share level ..." guard surfaces; unknown areas and
    ``expenses`` are skipped by the delegate (expenses stay editable)."""

    model_config = ConfigDict(extra="forbid")

    prefs: dict[_PREFERENCE_TOKEN, _PREFERENCE_TOKEN] = Field(
        default_factory=dict)


class HouseholdActionRequest(BaseModel):
    """Empty marker body for the leave / kick / regenerate actions ({}):
    ids travel in the path (5D conventions)."""

    model_config = ConfigDict(extra="forbid")


def _household_error(
        exc: household_commands.HouseholdCommandError) -> HTTPException:
    """Map typed household rejections onto the project error envelope."""
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _household_mutation_response(
        outcome: household_commands.HouseholdOutcome
) -> HouseholdMutationResponse:
    return HouseholdMutationResponse(
        changed=bool(outcome.changed),
        revision=outcome.revision,
        affected_ids=list(outcome.affected_ids)[:_MUTATION_IDS_CAP],
        message=outcome.message,
        invite_code=outcome.invite_code,
    )


def register_household_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so the read-only bare-app tests can keep
    # the two-argument registration; app.py passes the real CSRF guard for
    # the mutating household routes below (plan.py convention).
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/household", response_model=HouseholdResponse,
                responses=_ERROR_RESPONSES)
    def household(user: dict[str, Any] = Depends(current_user)) -> HouseholdResponse:
        view = household_commands.household_view(int(user["user_id"]))
        if view is None:
            return HouseholdResponse(household=None)
        return HouseholdResponse(household=HouseholdDataResponse(
            id=int(view["id"]),
            name=str(view["name"] or ""),
            membership_revision=int(view["membership_revision"]),
            owner_id=view["owner_id"],
            invite_code=view["invite_code"],
            share_prefs=dict(view["share_prefs"]),
            members=[
                HouseholdMemberResponse(
                    id=int(member["id"]),
                    display_name=str(member["display_name"] or ""),
                )
                for member in view["members"][:100]
            ],
            spending_by_category=view["spending_by_category"],
            spending_by_member=view["spending_by_member"],
        ))

    # ── 5G-G2 mutations ──────────────────────────────────────────────────────
    # Thin handlers: the service owns the ENTIRE idempotency lifecycle
    # (claim-first, default release-on-error, 5E-0b post-commit latch) and
    # every durable write.

    @router.post("/household", response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def create_household(
        body: HouseholdCreateRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.create(
                int(user["user_id"]), name=body.name,
                idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    @router.post("/household/join", response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def join_household(
        body: HouseholdJoinRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.join(
                int(user["user_id"]), invite_code=body.invite_code,
                idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    @router.post("/household/leave", response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def leave_household(
        body: HouseholdActionRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.leave(
                int(user["user_id"]), idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    @router.post("/household/members/{member_id}/kick",
                 response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def kick_household_member(
        member_id: RowId,
        body: HouseholdActionRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.kick(
                int(user["user_id"]), member_id=member_id,
                idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    @router.post("/household/share-prefs",
                 response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def update_share_prefs(
        body: HouseholdSharePrefsRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.save_share_prefs(
                int(user["user_id"]), prefs=body.prefs,
                idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    @router.post("/household/invite/regenerate",
                 response_model=HouseholdMutationResponse,
                 responses=_HOUSEHOLD_MUTATION_ERROR_RESPONSES)
    def regenerate_invite(
        body: HouseholdActionRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> HouseholdMutationResponse:
        try:
            outcome = household_commands.regenerate_invite(
                int(user["user_id"]), idempotency_key=idempotency_key)
        except household_commands.HouseholdCommandError as exc:
            raise _household_error(exc) from exc
        return _household_mutation_response(outcome)

    api.include_router(router)
