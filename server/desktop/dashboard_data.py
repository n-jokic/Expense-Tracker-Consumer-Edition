"""Bounded execution of validated semantic dashboard queries."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable
import math

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import db
from .contracts import ErrorResponse
from domain.dashboard_definition import MAX_RESULT_ROWS, validate_dashboard_definition
from domain.periods import custom_period, month_period
from .dashboard import DashboardQuery, compile_query
from .dashboard_api import _visible_query

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 403, 404, 405, 409, 422, 500)}
_SCALAR = str | int | float | bool | None


class PanelPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: DashboardQuery
    title: str = Field(default="Preview", max_length=120)


class DashboardPanelData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    panel_id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=120)
    query: dict[str, Any]
    rows: list[dict[str, _SCALAR]] = Field(max_length=500)


class DashboardDataResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard_id: str = Field(min_length=1, max_length=64)
    panels: list[DashboardPanelData] = Field(max_length=24)


class DashboardQueryUnsupported(ValueError):
    code = "DASHBOARD_QUERY_UNSUPPORTED"

    def __init__(self, kind: str, value: str) -> None:
        self.details = {"kind": kind, "value": value}
        super().__init__(
            f"dashboard {kind} '{value}' is not supported by the expense slice"
        )


def _error(message: str, code: str = "DASHBOARD_QUERY_INVALID",
           details: Any = None) -> HTTPException:
    return HTTPException(status_code=422, detail={
        "code": code, "message": message, "details": details,
    })


def _expense_frame(user_id: int, dashboard_scope: str, household_id: int | None) -> pd.DataFrame:
    if dashboard_scope == "PERSONAL":
        return db.get_expenses(user_id)
    if dashboard_scope == "HOUSEHOLD" and household_id is not None:
        return db.get_household_expenses(household_id)
    raise ValueError("dashboard scope is missing an authorized expense source")


def _dimension(frame: pd.DataFrame, name: str) -> pd.Series:
    if name == "month":
        dates = pd.to_datetime(frame["date"], errors="coerce")
        return dates.dt.strftime("%Y-%m").fillna("")
    if name == "date":
        dates = pd.to_datetime(frame["date"], errors="coerce")
        return dates.dt.strftime("%Y-%m-%d").fillna("")
    columns = {
        "category": "category", "merchant": "suggest_merchant", "currency": "currency",
        "trip": "trip_id", "trip_id": "trip_id", "member": "member",
    }
    column = columns.get(name)
    if column is None:
        raise ValueError(f"unsupported expense dimension: {name}")
    if column not in frame:
        if name in {"member", "merchant"}:
            raise DashboardQueryUnsupported("dimension", name)
        return pd.Series("", index=frame.index, dtype="string")
    # Missing persisted canonical values stay unclassified; never use description.
    return frame[column].fillna("").astype(str)


_SUPPORTED_EXPENSE_DIMENSIONS = {
    "month", "category", "merchant", "currency", "trip", "member",
}
_SUPPORTED_EXPENSE_FILTERS = {"month", "category", "merchant", "currency", "trip_id"}
_SUPPORTED_EXPENSE_SORT_FIELDS = _SUPPORTED_EXPENSE_DIMENSIONS | {
    "expense.total", "expense.count",
}
_TEXT_FILTERS = {"category", "merchant", "currency", "trip_id"}


def _validate_filter_value(item) -> None:
    values = item.value if item.operator == "in" else [item.value]
    if item.field in _TEXT_FILTERS and any(type(value) is not str for value in values):
        raise ValueError(f"{item.field} filter values must be text")
    if item.field == "month":
        for value in values:
            if type(value) is not str:
                raise ValueError("month filter values must be YYYY-MM")
            try:
                parsed = date.fromisoformat(f"{value}-01")
            except ValueError as exc:
                raise ValueError("month filter values must be YYYY-MM") from exc
            if parsed.strftime("%Y-%m") != value:
                raise ValueError("month filter values must be YYYY-MM")


def _validate_execution_query(query: DashboardQuery, scope: str | None = None) -> DashboardQuery:
    validated = DashboardQuery.model_validate(compile_query(query))
    if validated.dataset != "EXPENSES":
        raise DashboardQueryUnsupported("dataset", validated.dataset)
    if validated.metric not in {"expense.total", "expense.count"}:
        raise DashboardQueryUnsupported("metric", validated.metric)
    if validated.comparison != "NONE":
        raise DashboardQueryUnsupported("comparison", validated.comparison)
    for dimension in validated.dimensions:
        if dimension not in _SUPPORTED_EXPENSE_DIMENSIONS:
            raise DashboardQueryUnsupported("dimension", dimension)
    if scope == "PERSONAL" and "member" in validated.dimensions:
        raise DashboardQueryUnsupported("dimension", "member")
    for item in validated.filters:
        if item.field not in _SUPPORTED_EXPENSE_FILTERS:
            raise DashboardQueryUnsupported("filter_field", item.field)
        if item.field not in {"month"} and item.operator not in {
            "equals", "not_equals", "in",
        }:
            raise DashboardQueryUnsupported("filter_operator", item.operator)
        _validate_filter_value(item)
    for item in validated.sort:
        if item.field not in _SUPPORTED_EXPENSE_SORT_FIELDS:
            raise DashboardQueryUnsupported("sort_field", item.field)
        if item.field in _SUPPORTED_EXPENSE_DIMENSIONS and item.field not in validated.dimensions:
            raise DashboardQueryUnsupported("sort_field", item.field)
        if item.field in {"expense.total", "expense.count"} and item.field != validated.metric:
            raise DashboardQueryUnsupported("sort_field", item.field)
    return validated


def _effective_period(period):
    if period.mode == "DASHBOARD":
        return None
    if period.mode == "CURRENT":
        return month_period("current")
    if period.mode == "PREVIOUS":
        return month_period("previous")
    return custom_period(date.fromisoformat(period.start or ""),
                         date.fromisoformat(period.end or ""))


def _filtered_expenses(frame: pd.DataFrame, query: DashboardQuery) -> pd.DataFrame:
    if frame is None or frame.empty:
        return frame.iloc[0:0] if frame is not None else pd.DataFrame()
    selected = frame.copy()
    period = _effective_period(query.period)
    if period is not None:
        if "date" not in selected:
            raise ValueError("expense data has no date column for the requested period")
        dates = pd.to_datetime(selected["date"], errors="coerce")
        selected = selected[
            dates.notna()
            & (dates >= pd.Timestamp(period.start))
            & (dates < pd.Timestamp(period.end_exclusive))
        ]
    for item in query.filters:
        field = item.field
        values = _dimension(selected, field)
        value = item.value
        if item.operator == "equals":
            selected = selected[values == value]
        elif item.operator == "not_equals":
            selected = selected[values != value]
        elif item.operator == "in":
            selected = selected[values.isin(value)]
        elif item.operator == "greater_than":
            selected = selected[values > value]
        elif item.operator == "greater_than_or_equal":
            selected = selected[values >= value]
        elif item.operator == "less_than":
            selected = selected[values < value]
        elif item.operator == "less_than_or_equal":
            selected = selected[values <= value]
    return selected


def execute_query(query: DashboardQuery, frame: pd.DataFrame) -> list[dict[str, _SCALAR]]:
    """Execute the currently supported expense semantic slice."""
    validated = _validate_execution_query(query)
    selected = _filtered_expenses(frame, validated)
    dimensions = list(validated.dimensions)
    if selected is None or selected.empty:
        return []
    selected = selected.copy()
    selected["_amount"] = pd.to_numeric(
        selected["amount_eur"], errors="coerce",
    ).fillna(0.0)
    if dimensions:
        for dimension in dimensions:
            selected[f"_dimension_{dimension}"] = _dimension(selected, dimension)
        group_keys = [f"_dimension_{dimension}" for dimension in dimensions]
        grouped = selected.groupby(group_keys, dropna=False, sort=True)
        rows: list[dict[str, _SCALAR]] = []
        for keys, group in grouped:
            if not isinstance(keys, tuple):
                keys = (keys,)
            row = {dimension: str(value) for dimension, value in zip(dimensions, keys)}
            row[validated.metric] = (
                    float(group["_amount"].sum())
                    if validated.metric == "expense.total" else int(len(group))
                )
            rows.append(row)
    else:
        rows = []
        row = {}
        row[validated.metric] = (
                float(selected["_amount"].sum())
                if validated.metric == "expense.total" else int(len(selected))
            )
        rows.append(row)
    if validated.sort:
        for sort in reversed(validated.sort):
            rows.sort(key=lambda row: row.get(sort.field, ""),
                      reverse=sort.direction == "descending")
    else:
        rows.sort(key=lambda row: (-float(row.get(validated.metric, 0)),
                                   tuple(str(value) for value in row.values())))
    return rows[:validated.limit]


def _dashboard_panels(
    definition: Any, scope: str | None = None,
) -> list[tuple[str, str, DashboardQuery]]:
    definition = validate_dashboard_definition(definition)
    dashboard_filters = []
    aliases = {"account": "account_id", "member": "member_id", "trip": "trip_id"}
    for item in definition.get("filters", []):
        field = aliases.get(item["field"], item["field"])
        if field not in _SUPPORTED_EXPENSE_FILTERS:
            raise DashboardQueryUnsupported("filter_field", item["field"])
        dashboard_filters.append({**item, "field": field})

    def merge_filters(query_filters, overrides):
        merged = []
        for group in (dashboard_filters, query_filters, overrides):
            fields = {item["field"] for item in group}
            merged = [item for item in merged if item["field"] not in fields]
            merged.extend(group)
        return merged

    result = []
    for index, panel in enumerate(definition["panels"]):
        try:
            query_payload = dict(panel["query"])
            query_payload["filters"] = merge_filters(
                query_payload.get("filters", []), panel.get("filter_overrides", []),
            )
            if (query_payload["period"]["mode"] == "DASHBOARD"
                    and "period" in definition):
                query_payload["period"] = definition["period"]
            query = DashboardQuery.model_validate(query_payload)
        except ValueError as exc:
            raise ValueError(f"panel {index + 1} query is invalid") from exc
        _validate_execution_query(query, scope=scope)
        result.append((
            panel["id"], panel["title"],
            query,
        ))
    return result


def _validate_output_rows(rows: Any) -> list[dict[str, _SCALAR]]:
    if not isinstance(rows, list) or len(rows) > MAX_RESULT_ROWS:
        raise ValueError("panel output exceeds the 500 row limit")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("panel output rows must be objects")
        for key, value in row.items():
            if not isinstance(key, str) or not key or len(key) > 256:
                raise ValueError("panel output row keys are invalid")
            if value is None or type(value) is str or type(value) is bool or type(value) is int:
                continue
            if type(value) is float and math.isfinite(value):
                continue
            raise ValueError("panel output row values must be JSON scalars")
    return rows


def register_dashboard_data_routes(
    api,
    current_user: Callable[..., dict[str, Any]],
    require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.post("/panel-previews", response_model=DashboardPanelData,
                 responses=_ERROR_RESPONSES)
    def preview(
        body: PanelPreviewRequest,
        user: dict[str, Any] = Depends(require_csrf),
    ) -> DashboardPanelData:
        try:
            query = _validate_execution_query(body.query, scope="PERSONAL")
            compiled = compile_query(body.query)
            rows = _validate_output_rows(
                execute_query(query, db.get_expenses(int(user["user_id"]))))
        except DashboardQueryUnsupported as exc:
            raise _error(str(exc), exc.code, exc.details) from exc
        except (TypeError, ValueError) as exc:
            raise _error(str(exc)) from exc
        return DashboardPanelData(
            panel_id="preview", title=body.title, query=compiled, rows=rows,
        )

    @router.get("/dashboards/{dashboard_id}/data",
                response_model=DashboardDataResponse, responses=_ERROR_RESPONSES)
    def dashboard_data(
        dashboard_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> DashboardDataResponse:
        uid = int(user["user_id"])
        with db.get_session() as session:
            dashboard = _visible_query(session, uid).filter(
                db.Dashboard.id == dashboard_id,
            ).first()
            if dashboard is None:
                raise HTTPException(status_code=404, detail={
                    "code": "DASHBOARD_NOT_FOUND", "message": "Dashboard not found",
                })
            scope, household_id = dashboard.scope, dashboard.household_id
            definition = dashboard.definition_json
        try:
            panel_queries = _dashboard_panels(definition, scope=scope)
            frame = _expense_frame(uid, scope, household_id)
            panels = [
                DashboardPanelData(
                    panel_id=panel_id,
                    title=title,
                    query=compile_query(query),
                    rows=_validate_output_rows(execute_query(query, frame)),
                )
                for panel_id, title, query in panel_queries
            ]
        except DashboardQueryUnsupported as exc:
            raise _error(str(exc), exc.code, exc.details) from exc
        except (TypeError, ValueError) as exc:
            raise _error(str(exc)) from exc
        return DashboardDataResponse(dashboard_id=str(dashboard_id), panels=panels)

    api.include_router(router)
