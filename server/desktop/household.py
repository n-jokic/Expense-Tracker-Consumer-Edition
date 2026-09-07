"""Read-only Household membership data for the native desktop client."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

import db
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}


class HouseholdMemberResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    display_name: str = Field(max_length=160)


class HouseholdDataResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str = Field(max_length=160)
    membership_revision: int = Field(ge=0)
    members: list[HouseholdMemberResponse] = Field(max_length=100)


class HouseholdResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    household: HouseholdDataResponse | None = None


def register_household_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/household", response_model=HouseholdResponse, responses=_ERROR_RESPONSES)
    def household(user: dict[str, Any] = Depends(current_user)) -> HouseholdResponse:
        uid = int(user["user_id"])
        data = db.get_household_by_member(uid)
        if not data:
            return HouseholdResponse(household=None)
        members = [
            HouseholdMemberResponse(
                id=int(member["id"]),
                display_name=str(member["display_name"] or ""),
            )
            for member in db.get_household_members(int(data["id"]))[:100]
        ]
        return HouseholdResponse(household=HouseholdDataResponse(
            id=int(data["id"]),
            name=str(data["name"] or ""),
            membership_revision=max(int(data["membership_revision"] or 0), 0),
            members=members,
        ))

    api.include_router(router)
