"""Read-only Audit log home for the native desktop client.

Mirrors the legacy page (app_pages/audit_log.py): the latest N entries of
the user's OWN audit trail (per-user read — a household mate's changes are
never visible here), with an exact-match action filter and an agent-only
toggle. via_agent is computed with the legacy `_is_agent` discriminator
(app_pages/audit_log.py:33-43): action == "AGENT", or a JSON details blob
containing the quoted key `"via"` (MCP bookings routed through the same
audited commands).

Reader: the same read the legacy page's `queries.audit` (queries.py:263)
delegates to — db.get_audit_log, latest-first, capped at `limit`. The
route module calls it directly (the wealth.py route-module read precedent)
because queries.py's st.cache_data wrapper is inert outside a Streamlit
runtime: its version key freezes at 0, so the desktop server would serve
up-to-5-minute-stale windows right after a user mutation.

`details` is served as the RAW stored string (log_audit stores
json.dumps(...) for dict payloads); the client pretty-prints JSON blobs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

import db
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}

# Legacy audit-log page window ("Showing the latest 200 changes").
_AUDIT_DEFAULT_LIMIT = 200
_AUDIT_MAX_LIMIT = 1000


class AuditLogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    timestamp: datetime
    # #52: action/table_name are UNBOUNDED String columns in db.AuditLog, so
    # they are served exactly as stored (legacy parity). The previous
    # Field(max_length=160) caps made the read fail CLOSED: one oversized
    # legacy row failed response validation and turned every /audit-log
    # request into a 500 instead of degrading to "serve what is readable".
    action: str
    table_name: str
    # Raw stored details blob — the client pretty-prints JSON payloads.
    details: str
    via_agent: bool


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[AuditLogItem] = Field(max_length=_AUDIT_MAX_LIMIT)
    # count == len(rows): the post-filter, post-cap rendered row count
    # (same "count describes the rendered rows" decision as the 5E terms).
    count: int = Field(ge=0)


def _text(value: Any) -> str:
    """None/NaN-safe string coercion for DataFrame cell values."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return ""
    return str(value)


def _is_agent(action: Any, details: Any) -> bool:
    """Legacy `_is_agent` discriminator, verbatim semantics
    (app_pages/audit_log.py:33-43): AGENT actions, plus rows whose JSON
    details carry the quoted `"via"` key."""
    if str(action) == "AGENT":
        return True
    if isinstance(details, str) and details.strip().startswith("{"):
        return '"via"' in details
    return False


def register_audit_log_routes(api, current_user: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/audit-log", response_model=AuditLogResponse,
                responses=_ERROR_RESPONSES)
    def audit_log(
        limit: int = Query(_AUDIT_DEFAULT_LIMIT, ge=1, le=_AUDIT_MAX_LIMIT),
        action: str | None = Query(None, max_length=160),
        agent_only: bool = Query(False),
        user: dict[str, Any] = Depends(current_user),
    ) -> AuditLogResponse:
        uid = int(user["user_id"])
        # Window-then-filter, the legacy page's order: q.audit(limit=200)
        # loads the latest window, the action multiselect and agent toggle
        # narrow rows WITHIN it.
        frame = db.get_audit_log(uid, limit=limit)
        rows: list[AuditLogItem] = []
        if not frame.empty:
            for _, row in frame.iterrows():
                row_action = _text(row.get("action"))
                row_details = _text(row.get("details"))
                if action is not None and row_action != action:
                    continue
                if agent_only and not _is_agent(row_action, row_details):
                    continue
                rows.append(AuditLogItem(
                    id=int(row.get("id")),
                    timestamp=row.get("timestamp"),
                    action=row_action,
                    table_name=_text(row.get("table_name")),
                    details=row_details,
                    via_agent=_is_agent(row_action, row_details),
                ))
        return AuditLogResponse(rows=rows, count=len(rows))

    api.include_router(router)
