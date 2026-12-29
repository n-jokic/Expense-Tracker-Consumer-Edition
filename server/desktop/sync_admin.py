"""Paired phones and sync conflicts for the desktop client (NJO-14).

Thin handlers over services/sync_admin_commands.py. Resolving a conflict needs
its ``revision`` as If-Match, because the record can change after the list was
read. This is the owner's view: phones sync through api.py.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from services import sync_admin_commands
from .activity_mutations import MutationResponse
from .contracts import RowId
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _READ_ERRORS,
                           _WRITE_ERRORS, _response)


class PairedDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    last_sync_at: datetime | None
    expires_at: datetime | None


class ConflictField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    device: Any
    server: Any


class Conflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    table_name: str
    record_id: str
    title: str
    created_at: datetime | None
    record_exists: bool
    in_trash: bool
    fields: list[ConflictField]
    revision: str


class SyncOverview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    devices: list[PairedDevice]
    conflicts: list[Conflict]  # newest 100
    conflict_count: int


class PairingCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    payload: str
    qr: list[str]  # one string of 0 and 1 for each row


class ResolveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: Literal["device", "server"]


def register_sync_admin_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1/sync", tags=["sync"])

    @router.get("", response_model=SyncOverview, responses=_READ_ERRORS)
    def overview(user: dict[str, Any] = Depends(current_user)):
        return sync_admin_commands.sync_overview(int(user["user_id"]))

    @router.post("/pairing-codes", response_model=PairingCode,
                 responses=_CREATE_ERRORS)
    def create_pairing(user: dict[str, Any] = Depends(require_csrf)):
        return sync_admin_commands.create_pairing(int(user["user_id"]))

    @router.post("/devices/{device_id}/revoke", response_model=MutationResponse,
                 responses=_CREATE_ERRORS)
    def revoke_device(device_id: str, idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(sync_admin_commands.revoke_device(
            int(user["user_id"]), device_id, idempotency_key=idempotency_key))

    @router.post("/conflicts/{conflict_id}/resolve",
                 response_model=MutationResponse, responses=_WRITE_ERRORS)
    def resolve_conflict(conflict_id: RowId, body: ResolveInput,
                         if_match: str | None = _IF_MATCH,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(sync_admin_commands.resolve_conflict(
            int(user["user_id"]), conflict_id, body.choice, if_match=if_match,
            idempotency_key=idempotency_key))

    api.include_router(router)
