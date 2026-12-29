"""Authenticated dashboard catalog and revisioned CRUD routes.

Reads live here; every mutation is delegated to the owning service
(services/dashboard_commands.py — service-owned writes law). This module
keeps only routing, principal/CSRF wiring, request/response envelopes and
the mapping of typed command errors onto HTTP.
"""

from datetime import datetime, timezone
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, or_

from db import Dashboard, User, get_session
from domain.dashboard_definition import validate_dashboard_definition
from services import dashboard_commands
from .dashboard import DATASETS, DIMENSIONS, METRICS

Scope = Literal["PERSONAL", "HOUSEHOLD"]


def _definition(value: Any) -> dict[str, Any]:
    try:
        return validate_dashboard_definition(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc


def _naive_utc(value: datetime) -> datetime:
    """#57: reduce a stamp to the desktop API's majority wire shape —
    naive-UTC ISO WITHOUT a "Z", exactly what a SQLite round-trip yields.

    Evidence for the direction: travel's geocoded_at is exact-pinned naive
    (tests/test_desktop_travel.py), rewards' earned_at, the audit-log
    timestamps and settings' rates_updated_at all reach the wire as naive
    SQLite reloads, and insights has no datetime fields at all. The
    dashboard was the lone shape-flipper: create/PATCH answered with the
    in-Python aware-UTC stamp ("...Z") while every reload answered naive —
    the same field changed wire shape between calls. Normalizing DOWN to
    naive (instead of re-applying offsets after each reload) keeps the
    reload paths byte-identical to today's wire and only strips the fresh
    stamps."""
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class DashboardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    scope: Scope = "PERSONAL"
    definition_json: dict[str, Any]
    definition_version: int = Field(default=1, ge=1, le=100)
    is_default: bool = False

    @field_validator("name")
    @classmethod
    def name_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    _safe_definition = field_validator("definition_json")(_definition)

    @field_validator("definition_version", mode="before")
    @classmethod
    def whole_definition_version(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("definition_version must be a whole number")
        return value


class DashboardPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    scope: Scope | None = None
    definition_json: dict[str, Any] | None = None
    definition_version: int | None = Field(default=None, ge=1, le=100)
    is_default: bool | None = None

    @field_validator("name")
    @classmethod
    def name_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    _safe_definition = field_validator("definition_json")(_definition)

    @field_validator("definition_version", mode="before")
    @classmethod
    def whole_definition_version(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("definition_version must be a whole number")
        return value

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "DashboardPatch":
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("dashboard patch fields cannot be null")
        return self


class DashboardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    user_id: int
    name: str
    scope: Scope
    household_id: int | None
    definition_json: dict[str, Any]
    definition_version: int
    revision: int
    is_default: bool
    created_at: datetime
    updated_at: datetime

    _safe_definition = field_validator("definition_json")(_definition)

    # #57: normalize BOTH stamps on EVERY response path (create, list, GET,
    # PATCH and idempotent-replay records all funnel through this model),
    # so one field never flips between "...Z" and naive between calls.
    @field_validator("created_at", "updated_at")
    @classmethod
    def _naive_utc_stamps(cls, value: datetime) -> datetime:
        return _naive_utc(value)


def _command_error(exc: dashboard_commands.DashboardCommandError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _current_household(session, user_id: int) -> int | None:
    value = session.query(User.household_id).filter(User.id == user_id).scalar()
    return int(value) if value is not None else None


def _visible_query(session, user_id: int):
    household_id = _current_household(session, user_id)
    visible = Dashboard.user_id == user_id
    if household_id is not None:
        visible = or_(visible, and_(Dashboard.scope == "HOUSEHOLD",
                                    Dashboard.household_id == household_id))
    return session.query(Dashboard).filter(visible, Dashboard.deleted_at.is_(None))


def _body(dashboard) -> DashboardResponse:
    """Serialize an ORM row or a detached service DashboardRecord."""
    return DashboardResponse(
        id=str(dashboard.id), user_id=int(dashboard.user_id), name=dashboard.name,
        scope=dashboard.scope, household_id=dashboard.household_id,
        definition_json=dashboard.definition_json,
        definition_version=int(dashboard.definition_version),
        revision=int(dashboard.revision), is_default=bool(dashboard.is_default),
        created_at=dashboard.created_at, updated_at=dashboard.updated_at,
    )


def register_dashboard_routes(api, current_user: Callable[..., dict[str, Any]],
                              require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/dashboard-catalog")
    def catalog(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {
            "datasets": {name: dict(metadata) for name, metadata in DATASETS.items()},
            "metrics": {name: dict(metadata) for name, metadata in METRICS.items()},
            "dimensions": {name: dict(metadata) for name, metadata in DIMENSIONS.items()},
        }

    @router.get("/dashboards", response_model=list[DashboardResponse])
    def list_dashboards(user: dict[str, Any] = Depends(current_user)) -> list[DashboardResponse]:
        with get_session() as session:
            rows = (_visible_query(session, int(user["user_id"]))
                    .order_by(Dashboard.is_default.desc(), Dashboard.name.asc()).all())
            return [_body(row) for row in rows]

    @router.post("/dashboards", response_model=DashboardResponse, status_code=201)
    def create_dashboard(body: DashboardCreate,
                         idempotency_key: str | None = Header(
                             default=None, alias="Idempotency-Key"),
                         user: dict[str, Any] = Depends(require_csrf)) -> DashboardResponse:
        try:
            record = dashboard_commands.create_dashboard(
                int(user["user_id"]), name=body.name, scope=body.scope,
                definition_json=body.definition_json,
                definition_version=body.definition_version,
                is_default=body.is_default,
                idempotency_key=idempotency_key)
        except dashboard_commands.DashboardCommandError as exc:
            raise _command_error(exc) from exc
        return _body(record)

    @router.get("/dashboards/{dashboard_id}", response_model=DashboardResponse)
    def get_dashboard(dashboard_id: str,
                      user: dict[str, Any] = Depends(current_user)) -> DashboardResponse:
        with get_session() as session:
            dashboard = _visible_query(session, int(user["user_id"])).filter(
                Dashboard.id == dashboard_id).first()
            if dashboard is None:
                raise HTTPException(status_code=404, detail={
                    "code": "DASHBOARD_NOT_FOUND", "message": "Dashboard not found"})
            return _body(dashboard)

    @router.patch("/dashboards/{dashboard_id}", response_model=DashboardResponse)
    def update_dashboard(dashboard_id: str, body: DashboardPatch,
                         if_match: str | None = Header(default=None, alias="If-Match"),
                         idempotency_key: str | None = Header(
                             default=None, alias="Idempotency-Key"),
                         user: dict[str, Any] = Depends(require_csrf)) -> DashboardResponse:
        try:
            record = dashboard_commands.update_dashboard(
                int(user["user_id"]), dashboard_id,
                body.model_dump(exclude_unset=True), if_match=if_match,
                idempotency_key=idempotency_key)
        except dashboard_commands.DashboardCommandError as exc:
            raise _command_error(exc) from exc
        return _body(record)

    @router.delete("/dashboards/{dashboard_id}")
    def delete_dashboard(dashboard_id: str,
                         if_match: str | None = Header(default=None, alias="If-Match"),
                         idempotency_key: str | None = Header(
                             default=None, alias="Idempotency-Key"),
                         user: dict[str, Any] = Depends(require_csrf)) -> dict[str, Any]:
        try:
            record = dashboard_commands.soft_delete_dashboard(
                int(user["user_id"]), dashboard_id, if_match=if_match,
                idempotency_key=idempotency_key)
        except dashboard_commands.DashboardCommandError as exc:
            raise _command_error(exc) from exc
        return {"deleted": True, "revision": record.revision}

    api.include_router(router)
