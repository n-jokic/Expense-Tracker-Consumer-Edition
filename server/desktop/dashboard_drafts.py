"""Safe, bounded dashboard draft proposals without raw query execution."""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from domain.dashboard_definition import validate_dashboard_definition
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 403, 405, 422, 500)}


def _definition(value: Any) -> dict[str, Any]:
    try:
        return validate_dashboard_definition(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc


class DashboardDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=4000)
    current_definition: dict[str, Any] = Field(
        default_factory=lambda: {"schema_version": 1, "panels": []},
    )

    @field_validator("instruction")
    @classmethod
    def instruction_text(cls, value: str) -> str:
        return value.strip()

    _safe_definition = field_validator("current_definition")(_definition)


class DashboardDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["READY", "NEEDS_CLARIFICATION"]
    definition_json: dict[str, Any] | None = None
    explanation: str = Field(max_length=500)
    warnings: list[str] = Field(max_length=5)
    question: str | None = Field(default=None, max_length=300)
    diff: dict[str, Any] | None = None

    @field_validator("definition_json")
    @classmethod
    def output_definition(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if value is None else _definition(value)

    @model_validator(mode="after")
    def output_status_matches_definition(self) -> "DashboardDraftResponse":
        has_definition = self.definition_json is not None
        if (self.status == "READY") != has_definition:
            raise ValueError("READY drafts must contain exactly one validated definition")
        if self.status == "NEEDS_CLARIFICATION" and not self.question:
            raise ValueError("clarification drafts must contain a question")
        return self


def _manual_draft(instruction: str, current: dict[str, Any]) -> DashboardDraftResponse:
    words = instruction.casefold()
    if not any(word in words for word in ("spend", "expense", "budget")):
        return DashboardDraftResponse(
            status="NEEDS_CLARIFICATION",
            explanation="Choose the financial measure for the new dashboard panel.",
            warnings=[],
            question="Would you like a spending-by-month panel?",
        )
    import uuid

    panel_id = str(uuid.uuid4())
    definition = {
        **current,
        "panels": [*current.get("panels", []), {
            "id": panel_id,
            "title": "Spending by month",
            "visualization": "Line",
            "format": "currency",
            "query": {
                "dataset": "EXPENSES",
                "metric": "expense.total",
                "dimensions": ["month"],
                "period": {"mode": "DASHBOARD"},
            },
        }],
    }
    if "replace" in words:
        definition["panels"] = [definition["panels"][-1]]
        if "layouts" in definition:
            definition["layouts"] = {
                breakpoint: [
                    {**item, "i": panel_id}
                    for item in entries[:1]
                ]
                for breakpoint, entries in definition["layouts"].items()
            }
    try:
        cleaned = validate_dashboard_definition(definition)
    except ValueError as exc:
        return DashboardDraftResponse(
            status="NEEDS_CLARIFICATION",
            explanation="The draft would exceed a dashboard safety limit.",
            warnings=[str(exc)],
            question="Would you like to replace an existing panel instead?",
            diff={"added_panel_id": panel_id},
        )
    return DashboardDraftResponse(
        status="READY",
        definition_json=cleaned,
        explanation="Prepared a validated spending-by-month panel for review.",
        warnings=["Review the draft before saving it."],
        diff={"added_panel_id": panel_id, "replaced": "replace" in words},
    )


def register_dashboard_draft_routes(
    api,
    require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.post("/dashboard-drafts", response_model=DashboardDraftResponse,
                 responses=_ERROR_RESPONSES)
    def draft(
        body: DashboardDraftRequest,
        user: dict[str, Any] = Depends(require_csrf),
    ) -> DashboardDraftResponse:
        return _manual_draft(body.instruction, body.current_definition)

    api.include_router(router)
