"""Strict, versioned dashboard definitions shared by every trust boundary."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any


SCHEMA_VERSION = 1
MAX_PANELS = 24
MAX_RESULT_ROWS = 500
MAX_FILTERS = 20
MAX_DIMENSIONS = 2
MAX_SORT_FIELDS = 2
MAX_DEFINITION_BYTES = 64_000
MAX_DEFINITION_DEPTH = 8
MAX_DEFINITION_ITEMS = 1_000
MAX_FILTER_VALUES = 20
MAX_LAYOUT_ITEMS = MAX_PANELS
MAX_LAYOUT_Y = 10_000
MAX_LAYOUT_HEIGHT = 100


class DashboardDefinitionError(ValueError):
    """Raised when a dashboard definition is not safe and canonical."""


def _dataset(metrics: tuple[str, ...], dimensions: tuple[str, ...],
             filters: tuple[str, ...] | None = None) -> dict[str, tuple[str, ...]]:
    return {"metrics": metrics, "dimensions": dimensions,
            "filters": filters or dimensions}


DATASETS = {
    "EXPENSES": _dataset(
        ("expense.total", "expense.count", "expense.average", "expense.change", "expense.share"),
        ("month", "quarter", "year", "category", "merchant", "currency", "account", "trip", "member"),
        ("month", "category", "merchant", "currency", "account_id", "trip_id", "member_id"),
    ),
    "INCOME": _dataset(
        ("income.total", "income.count", "income.source_contribution"),
        ("month", "quarter", "year", "source", "income_source", "currency", "account", "member"),
        ("month", "source", "income_source", "currency", "account_id", "member_id"),
    ),
    "CASH_FLOW": _dataset(
        ("cash_flow.net_flow", "cash_flow.cumulative_balance", "cash_flow.forecast"),
        ("month", "quarter", "year", "account", "member"),
        ("month", "currency", "account_id", "member_id"),
    ),
    "BUDGETS": _dataset(
        ("budget.allocation", "budget.actual", "budget.remaining", "budget.utilization", "budget.variance"),
        ("month", "quarter", "year", "category", "budget", "member"),
        ("month", "category", "budget_id", "member_id"),
    ),
    "SAVINGS": _dataset(
        ("savings.balance", "savings.contributions", "savings.goal_progress"),
        ("month", "quarter", "year", "goal", "account", "member"),
        ("month", "goal", "account_id", "member_id"),
    ),
    "DEBT": _dataset(
        ("debt.outstanding_balance", "debt.payments", "debt.payoff_progress"),
        ("month", "quarter", "year", "account", "member"),
        ("month", "account_id", "member_id"),
    ),
    "WEALTH": _dataset(
        ("wealth.total_value", "wealth.allocation", "wealth.gain_loss"),
        ("month", "quarter", "year", "account", "member"),
        ("month", "account_id", "member_id"),
    ),
    "TRAVEL": _dataset(
        ("travel.envelope", "travel.spend", "travel.remaining_amount", "travel.daily_pace", "travel.projected_total"),
        ("month", "quarter", "year", "category", "merchant", "currency", "trip", "destination", "member"),
        ("month", "category", "merchant", "currency", "trip_id", "member_id"),
    ),
    "RECURRING": _dataset(
        ("recurring.scheduled_amount", "recurring.next_due", "recurring.category_total", "recurring.merchant_total"),
        ("month", "quarter", "year", "category", "merchant", "currency", "account"),
        ("month", "category", "merchant", "currency", "account_id"),
    ),
}

VISUALIZATIONS = ("KPI", "Line", "Area", "Bar", "Stacked bar", "Donut", "Table")
FORMATS = ("AUTO", "NUMBER", "CURRENCY", "PERCENT", "INTEGER", "DECIMAL", "COMPACT")
LAYOUTS = {"desktop": 12, "tablet": 8, "mobile": 4}
COMPARISONS = ("NONE", "PREVIOUS_PERIOD", "PREVIOUS_YEAR")
PERIOD_MODES = ("DASHBOARD", "CURRENT", "PREVIOUS", "CUSTOM")
FILTER_FIELDS = {
    "category", "merchant", "currency", "account", "account_id", "trip", "trip_id",
    "member", "member_id", "income_source", "source", "budget", "budget_id", "goal",
    "date", "month",
}
FILTER_OPERATORS = {
    "equals", "not_equals", "in", "greater_than", "greater_than_or_equal",
    "less_than", "less_than_or_equal",
}
ALLOWED_DATASETS = frozenset(DATASETS)
ALLOWED_VISUALIZATIONS = frozenset(VISUALIZATIONS)
ALLOWED_FORMATS = frozenset(FORMATS)

_UNSAFE_TEXT = re.compile(
    r"(?:\b(?:https?|ftp|file|mailto|tel|data|javascript):|//\S|www\.|"
    r"<|>|--|;|\b(?:select|insert|update|delete|drop|alter|create|union|exec)\b|"
    r"\b(?:eval|function|alert|confirm|prompt|console)\s*\(|=>|"
    r"\b(?:window|document|globalThis)\s*\.)",
    re.IGNORECASE,
)
_UNSAFE_KEYS = {
    "sql", "sql_query", "html", "html_body", "javascript", "js", "script", "code",
    "vega", "vega_spec", "vega_lite", "spec", "specification", "url", "href", "src",
    "expression", "expr",
}


def _error(message: str) -> None:
    raise DashboardDefinitionError(message)


def _safe_copy(value: Any, *, depth: int = 0, seen: set[int] | None = None,
               count: list[int] | None = None, unsafe_text: bool = True) -> Any:
    """Copy only JSON primitives/containers while enforcing resource bounds."""
    count = [0] if count is None else count
    if depth > MAX_DEFINITION_DEPTH:
        _error("dashboard definition is too deeply nested")
    if type(value) is dict:
        identity = id(value)
        seen = set() if seen is None else seen
        if identity in seen:
            _error("dashboard definition is cyclic")
        seen.add(identity)
        count[0] += len(value)
        if count[0] > MAX_DEFINITION_ITEMS:
            _error("dashboard definition has too many values")
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 256:
                _error("dashboard definition keys are invalid")
            normalized_key = key.casefold().replace("-", "_").replace(" ", "_")
            if normalized_key in _UNSAFE_KEYS:
                _error("dashboard definition contains executable fields")
            if unsafe_text and _UNSAFE_TEXT.search(key):
                _error("dashboard definition contains unsafe text")
            result[key] = _safe_copy(item, depth=depth + 1, seen=seen,
                                     count=count, unsafe_text=unsafe_text)
        seen.remove(identity)
        return result
    if type(value) is list:
        identity = id(value)
        seen = set() if seen is None else seen
        if identity in seen:
            _error("dashboard definition is cyclic")
        seen.add(identity)
        count[0] += len(value)
        if count[0] > MAX_DEFINITION_ITEMS:
            _error("dashboard definition has too many values")
        result = [_safe_copy(item, depth=depth + 1, seen=seen,
                             count=count, unsafe_text=unsafe_text) for item in value]
        seen.remove(identity)
        return result
    if type(value) is str:
        if len(value) > 256 or (unsafe_text and _UNSAFE_TEXT.search(value)):
            _error("dashboard definition contains unsafe text")
        return value
    if value is None or type(value) is bool or type(value) is int:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            _error("dashboard definition contains a non-finite number")
        return value
    _error("dashboard definition must contain JSON values")


def _bounded_json(value: Any) -> dict | list:
    result = _safe_copy(value)
    try:
        encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DashboardDefinitionError("dashboard definition must contain JSON values") from exc
    if len(encoded.encode("utf-8")) > MAX_DEFINITION_BYTES:
        _error("dashboard definition is too large")
    return result


def _object(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        _error(f"{label} must be an object")
    return value


def _list(value: Any, label: str, maximum: int) -> list:
    if not isinstance(value, list) or len(value) > maximum:
        _error(f"{label} must contain at most {maximum} items")
    return value


def _text(value: Any, label: str, *, minimum: int = 1, maximum: int = 256) -> str:
    if not isinstance(value, str) or not minimum <= len(value) <= maximum:
        _error(f"{label} must be {minimum}..{maximum} characters of text")
    return value.strip() if label.endswith("title") else value


def _enum(value: Any, aliases: Mapping[str, str], label: str) -> str:
    if not isinstance(value, str):
        _error(f"{label} is invalid")
    key = value.casefold().replace("-", "_").replace(" ", "_")
    try:
        return aliases[key]
    except KeyError as exc:
        _error(f"{label} is not allowed")
        raise exc


def _uuid(value: Any, label: str) -> str:
    if not isinstance(value, str):
        _error(f"{label} must be a UUID")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError, TypeError) as exc:
        raise DashboardDefinitionError(f"{label} must be a UUID") from exc
    return str(parsed)


def _date(value: Any, label: str) -> str:
    if not isinstance(value, str):
        _error(f"{label} must be an ISO date")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise DashboardDefinitionError(f"{label} must be an ISO date") from exc
    return value


def validate_period(value: Any) -> dict[str, Any]:
    period = _object(value, "period")
    unknown = set(period) - {"mode", "start", "end"}
    if unknown:
        _error("period contains unknown fields")
    mode = period.get("mode")
    if not isinstance(mode, str) or mode not in PERIOD_MODES:
        _error("period mode is not allowed")
    result: dict[str, Any] = {"mode": mode}
    if mode == "CUSTOM":
        if "start" not in period or "end" not in period:
            _error("custom period requires start and end")
        start = _date(period["start"], "period start")
        end = _date(period["end"], "period end")
        if start >= end:
            _error("period end must be after start")
        result.update(start=start, end=end)
    elif set(period) - {"mode"}:
        _error("only custom periods may contain dates")
    return result


def _scalar(value: Any, label: str) -> str | int | float | bool:
    if type(value) is str:
        if len(value) > 256 or _UNSAFE_TEXT.search(value):
            _error(f"{label} contains unsafe text")
        return value
    if type(value) is bool or type(value) is int:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    _error(f"{label} must be a JSON scalar")


def validate_filter(value: Any, *, allowed_fields: set[str] | frozenset[str] | None = None,
                    label: str = "filter") -> dict[str, Any]:
    item = _object(value, label)
    if set(item) != {"field", "operator", "value"}:
        _error(f"{label} has unknown or missing fields")
    field = item["field"]
    if not isinstance(field, str) or field not in (allowed_fields or FILTER_FIELDS):
        _error(f"{label} field is not allowed")
    operator = item["operator"]
    if not isinstance(operator, str) or operator not in FILTER_OPERATORS:
        _error(f"{label} operator is not allowed")
    raw_value = item["value"]
    if operator == "in":
        if not isinstance(raw_value, list) or not 1 <= len(raw_value) <= MAX_FILTER_VALUES:
            _error(f"{label} in values are bounded and non-empty")
        value = [_scalar(entry, f"{label} value") for entry in raw_value]
    else:
        if isinstance(raw_value, list):
            _error(f"{label} comparison requires a scalar")
        value = _scalar(raw_value, f"{label} value")
    return {"field": field, "operator": operator, "value": value}


def validate_query(value: Any) -> dict[str, Any]:
    query = _object(value, "query")
    allowed = {"dataset", "metric", "dimensions", "filters", "period", "comparison", "sort", "limit"}
    if set(query) - allowed:
        _error("query contains unknown fields")
    dataset = query.get("dataset")
    if not isinstance(dataset, str) or dataset not in DATASETS:
        _error("query dataset is not allowed")
    catalog = DATASETS[dataset]
    metric = query.get("metric")
    if not isinstance(metric, str) or metric not in catalog["metrics"]:
        _error("query metric is not allowed for dataset")
    dimensions = query.get("dimensions", [])
    if not isinstance(dimensions, list) or len(dimensions) > MAX_DIMENSIONS:
        _error("query supports at most two dimensions")
    if any(not isinstance(item, str) or item not in catalog["dimensions"] for item in dimensions):
        _error("query dimension is not allowed for dataset")
    if len(set(dimensions)) != len(dimensions):
        _error("query dimensions must be unique")
    filters = query.get("filters", [])
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        _error("query has too many filters")
    filters = [validate_filter(item, allowed_fields=set(catalog["filters"]), label="query filter")
               for item in filters]
    period = validate_period(query.get("period", {"mode": "DASHBOARD"}))
    comparison = query.get("comparison", "NONE")
    if not isinstance(comparison, str) or comparison not in COMPARISONS:
        _error("query comparison is not allowed")
    sort = query.get("sort", [])
    if not isinstance(sort, list) or len(sort) > MAX_SORT_FIELDS:
        _error("query has too many sort fields")
    sort_result = []
    valid_sort_fields = set(catalog["metrics"]) | set(catalog["dimensions"])
    for item in sort:
        sort_item = _object(item, "sort field")
        if set(sort_item) != {"field", "direction"}:
            _error("sort field has unknown or missing fields")
        if sort_item["field"] not in valid_sort_fields:
            _error("sort field is not allowed")
        if sort_item["direction"] not in {"ascending", "descending"}:
            _error("sort direction is not allowed")
        sort_result.append({"field": sort_item["field"], "direction": sort_item["direction"]})
    limit = query.get("limit", 100)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULT_ROWS:
        _error("query limit must be 1..500")
    return {
        "dataset": dataset, "metric": metric, "dimensions": list(dimensions),
        "filters": filters, "period": period, "comparison": comparison,
        "sort": sort_result, "limit": limit,
    }


def _validate_layouts(value: Any, panel_ids: set[str]) -> dict[str, list[dict[str, int | str]]]:
    layouts = _object(value, "layouts")
    if set(layouts) - set(LAYOUTS):
        _error("layout breakpoint is not allowed")
    result = {}
    for breakpoint, columns in LAYOUTS.items():
        entries = layouts.get(breakpoint, [])
        if not isinstance(entries, list) or len(entries) > MAX_LAYOUT_ITEMS:
            _error(f"{breakpoint} layout is too large")
        seen: set[str] = set()
        cleaned = []
        for entry in entries:
            item = _object(entry, f"{breakpoint} layout item")
            id_keys = [key for key in ("i", "id", "panel_id") if key in item]
            if len(id_keys) != 1 or set(item) - {id_keys[0], "x", "y", "w", "h"}:
                _error(f"{breakpoint} layout item has unknown or missing fields")
            panel_id = _uuid(item[id_keys[0]], "layout panel id")
            if panel_id not in panel_ids or panel_id in seen:
                _error("layout references an unknown or duplicate panel")
            seen.add(panel_id)
            numbers = {}
            for key in ("x", "y", "w", "h"):
                number = item.get(key)
                if isinstance(number, bool) or not isinstance(number, int):
                    _error(f"layout {key} must be a whole number")
                numbers[key] = number
            if numbers["x"] < 0 or numbers["y"] < 0 or numbers["y"] > MAX_LAYOUT_Y:
                _error("layout position is out of bounds")
            if not 1 <= numbers["w"] <= columns or not 1 <= numbers["h"] <= MAX_LAYOUT_HEIGHT:
                _error("layout size is out of bounds")
            if numbers["x"] + numbers["w"] > columns:
                _error("layout item exceeds the grid width")
            cleaned.append({"i": panel_id, **numbers})
        result[breakpoint] = cleaned
    return result


def _metadata(value: Any, label: str) -> dict[str, Any]:
    metadata = _object(value, label)
    if len(metadata) > 32:
        _error(f"{label} is too large")
    return metadata


def validate_dashboard_definition(value: Any) -> dict[str, Any]:
    """Return a canonical, JSON-safe dashboard definition or raise."""
    definition = _bounded_json(value)
    if not isinstance(definition, dict):
        _error("dashboard definition must be an object")
    allowed = {"schema_version", "period", "filters", "panels", "layouts", "metadata"}
    if set(definition) - allowed:
        _error("dashboard definition contains unknown fields")
    version = definition.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        _error("unsupported dashboard schema version")
    panels = definition.get("panels")
    if not isinstance(panels, list) or len(panels) > MAX_PANELS:
        _error("dashboard definitions support at most 24 panels")
    cleaned_panels = []
    panel_ids: set[str] = set()
    for index, raw_panel in enumerate(panels, 1):
        panel = _object(raw_panel, f"panel {index}")
        allowed_panel = {
            "id", "title", "visualization", "format", "query", "filter_overrides",
            "filters", "metadata",
        }
        if set(panel) - allowed_panel:
            _error(f"panel {index} contains unknown fields")
        required = {"id", "title", "visualization", "format", "query"}
        if required - set(panel):
            _error(f"panel {index} is missing required fields")
        panel_id = _uuid(panel["id"], f"panel {index} id")
        if panel_id in panel_ids:
            _error("panel IDs must be unique")
        panel_ids.add(panel_id)
        title = _text(panel["title"], f"panel {index} title", maximum=120)
        if not title:
            _error(f"panel {index} title must not be blank")
        visualization = _enum(
            panel["visualization"],
            {value.casefold().replace(" ", "_"): value for value in VISUALIZATIONS},
            f"panel {index} visualization",
        )
        formatted = _enum(
            panel["format"],
            {value.casefold(): value for value in FORMATS},
            f"panel {index} format",
        )
        query = validate_query(panel["query"])
        cleaned_panel = {
            "id": panel_id, "title": title, "visualization": visualization,
            "format": formatted, "query": query,
        }
        if "filter_overrides" in panel and "filters" in panel:
            _error(f"panel {index} cannot define both filters and filter_overrides")
        override_key = "filter_overrides" if "filter_overrides" in panel else "filters"
        if override_key in panel:
            overrides = _list(panel[override_key], "panel filter overrides", MAX_FILTERS)
            cleaned_panel["filter_overrides"] = [
                validate_filter(item, allowed_fields=set(DATASETS[query["dataset"]]["filters"]),
                                label="panel filter override")
                for item in overrides
            ]
        if "metadata" in panel:
            cleaned_panel["metadata"] = _metadata(panel["metadata"], "panel metadata")
        cleaned_panels.append(cleaned_panel)
    result: dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    if "period" in definition:
        result["period"] = validate_period(definition["period"])
    if "filters" in definition:
        filters = _list(definition["filters"], "dashboard filters", MAX_FILTERS)
        result["filters"] = [validate_filter(item, label="dashboard filter") for item in filters]
    result["panels"] = cleaned_panels
    if "layouts" in definition:
        result["layouts"] = _validate_layouts(definition["layouts"], panel_ids)
    if "metadata" in definition:
        result["metadata"] = _metadata(definition["metadata"], "dashboard metadata")
    return result


validate_definition = validate_dashboard_definition
