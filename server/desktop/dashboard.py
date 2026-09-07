"""Allowlisted semantic dashboard query models and compiler."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from domain.dashboard_definition import (
    COMPARISONS,
    DATASETS as _DATASETS,
    FILTER_OPERATORS,
    FORMATS,
    MAX_DIMENSIONS,
    MAX_FILTERS,
    MAX_RESULT_ROWS,
    MAX_SORT_FIELDS,
    PERIOD_MODES,
    VISUALIZATIONS,
    validate_filter,
    validate_period,
    validate_query,
)


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    return value


DATASETS = _freeze({
    name: {key: metadata[key] for key in ("metrics", "dimensions", "filters")}
    for name, metadata in _DATASETS.items()
})
METRICS = _freeze({
    metric: {"type": "number"}
    for metadata in _DATASETS.values()
    for metric in metadata["metrics"]
})
DIMENSIONS = _freeze({
    dimension: {"type": "category"}
    for metadata in _DATASETS.values()
    for dimension in metadata["dimensions"]
})

Operator = Literal[
    "equals", "not_equals", "in", "greater_than", "greater_than_or_equal",
    "less_than", "less_than_or_equal",
]
Comparison = Literal["NONE", "PREVIOUS_PERIOD", "PREVIOUS_YEAR"]
PeriodMode = Literal["DASHBOARD", "CURRENT", "PREVIOUS", "CUSTOM"]
Scalar = str | int | float | bool


def _plain(value: Any, seen: set[int] | None = None) -> Any:
    """Dump nested Pydantic models without coercing hostile values."""
    if isinstance(value, BaseModel):
        return _plain({key: item for key, item in value.__dict__.items()
                       if item is not None}, seen)
    if isinstance(value, dict):
        seen = set() if seen is None else seen
        if id(value) in seen:
            return value
        seen.add(id(value))
        result = {key: _plain(item, seen) for key, item in value.items()}
        seen.remove(id(value))
        return result
    if isinstance(value, list):
        seen = set() if seen is None else seen
        if id(value) in seen:
            return value
        seen.add(id(value))
        result = [_plain(item, seen) for item in value]
        seen.remove(id(value))
        return result
    return value


class DashboardFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    operator: Operator
    value: Scalar | list[Scalar]

    @model_validator(mode="before")
    @classmethod
    def validate_input(cls, value: Any) -> dict[str, Any]:
        return validate_filter(_plain(value))


class DashboardPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: PeriodMode
    start: str | None = None
    end: str | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_input(cls, value: Any) -> dict[str, Any]:
        return validate_period(_plain(value))


class DashboardSort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    direction: Literal["ascending", "descending"]


class DashboardQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    metric: str
    dimensions: list[str] = Field(default_factory=list, max_length=MAX_DIMENSIONS)
    filters: list[DashboardFilter] = Field(default_factory=list, max_length=MAX_FILTERS)
    period: DashboardPeriod = Field(default_factory=lambda: DashboardPeriod(mode="DASHBOARD"))
    comparison: Comparison = "NONE"
    sort: list[DashboardSort] = Field(default_factory=list, max_length=MAX_SORT_FIELDS)
    limit: int = Field(default=100, ge=1, le=MAX_RESULT_ROWS)

    @model_validator(mode="before")
    @classmethod
    def validate_input(cls, value: Any) -> dict[str, Any]:
        return validate_query(_plain(value))


def _query_payload(query: DashboardQuery) -> dict[str, Any]:
    return _plain(query.__dict__)


def compile_query(query: DashboardQuery) -> dict[str, Any]:
    """Validate and compile a query model into a non-executable plan."""
    if not isinstance(query, DashboardQuery):
        raise TypeError("compile_query expects DashboardQuery")
    validated = DashboardQuery.model_validate(_query_payload(query))
    return validate_query(_query_payload(validated))


__all__ = [
    "COMPARISONS", "DATASETS", "DIMENSIONS", "DashboardFilter", "DashboardPeriod",
    "DashboardQuery", "DashboardSort", "FILTER_OPERATORS", "FORMATS", "METRICS",
    "PERIOD_MODES", "VISUALIZATIONS", "compile_query",
]
