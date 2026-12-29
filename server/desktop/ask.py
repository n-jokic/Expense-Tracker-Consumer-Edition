"""Desktop web Ask surface (Wave 8-C): POST /api/web/v1/ask and
POST /api/web/v1/ask/apply.

The reference contract is the MOBILE wire — api.py /api/v2/ask and
/api/v2/ask/apply — NOT the legacy chat page (app_pages/ask.py is UI
inspiration only). Mirrored semantics:

* Deterministic-FIRST. ``ai.orchestrator.try_deterministic`` runs with
  ``settings={}`` exactly like mobile: the A7 mutation-proposal gate and
  the fast-route tool answers are computed WITHOUT any model, and
  proposals are returned, never executed. Ask is a READ on the database.
* Honest degradation. When the deterministic surface returns None the
  response carries ``requires_local_model=true`` plus a helpful message —
  the mobile shape, minus mobile's sync ``protocol_version`` (sync is not
  a desktop concern — documented wire delta).
* Apply has the outcomes of api.py apply: the rolling-24h agent cap (429
  AGENT_MUTATION_RATE_LIMITED), budget_change-only (422
  UNSUPPORTED_PROPOSAL_TYPE), the confirm-threshold gate (200
  requires_confirmation with threshold_eur), full server-side
  re-validation (400 PROPOSAL_INVALID), and the agent-mutation counter
  tick after each real application. The proposal is never trusted blindly.
  Unlike mobile, the year and month are required: only the period that the
  user saw may change.

DESKTOP DELTAS from the mobile wire (each deliberate):

1. Provider policy. Mobile answers deterministically or points at the
   desktop. The desktop IS the desktop: when the deterministic surface
   cannot answer and a provider is actually usable from the user's stored
   AI settings, the full bounded orchestrator (``orchestrate``) answers —
   legacy-parity with app_pages/ask.py, which has always allowed API
   providers. The Ask page says what reaches an external provider, and the
   AI-01 sanitizer modes are provider-aware INSIDE the orchestrator
   (external prompts carry redacted tool results, which can include
   transaction rows). A
   LOCAL provider counts as usable only when ``llm.local_runtime_status``
   is ready; anything else reports ``requires_local_model=true`` honestly.
   The planner runs with ``offer_changes=True``: a model never writes. Its
   mutation call comes back as ``change``, whatever the amount. The page shows
   it, and only the user's Confirm button sends it, to the same endpoint as the
   form for such an entry (Idempotency-Key, and the ``revision`` as If-Match
   for an edit or a delete). So these changes do not count as agent changes.
2. Idempotency and revision. Apply accepts an OPTIONAL Idempotency-Key and
   REQUIRES the proposal's ``revision`` as If-Match (428 without it, 409
   PROPOSAL_REVISION_CONFLICT when that budget changed since). The claim,
   the checks, the write, the counter tick and the stored result share ONE
   transaction in services.budget_commands.apply_budget_proposal. A
   committed key replays before the cap and the revision check; key reuse
   with a different payload is 409 IDEMPOTENCY_KEY_REUSED.
3. CSRF. Both routes are POSTs and take the desktop family CSRF guard
   (``require_csrf``): a session cookie plus X-CSRF-Token.
4. Outbound sanitizer. Every string leaving this module passes the
   ai.safety boundary: answer/error/diagnostic/message run through
   ``sanitize_outbound_text`` (credential/path/email redaction) and
   ``sanitize_untrusted_text`` (newline collapse + length cap — the
   instruction-injection defense), and tool results / proposals are
   structurally sanitized with ``sanitize_tool_result(external=False)``
   (local display mode: the browser belongs to the same authenticated
   user, so identifiers may render, but credentials and sensitive-keyed
   values are still redacted). Script-tag neutralization for BROWSER
   rendering is the client's text-escaping job (AskPage renders strings
   as text, never HTML); this module guarantees the wire payload is
   newline-collapsed, length-capped, and free of credential-shaped data.

Layering: this module holds no sessions and no ORM references. Ask
delegates to ai.orchestrator — the owning service for ask, exactly the
layer api.py calls. Apply delegates to services.budget_commands.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ai.safety import (sanitize_outbound_text, sanitize_tool_result,
                       sanitize_untrusted_text)
from domain.errors import error_responses as _error_responses
from .contracts import ErrorResponse

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 403, 404, 405, 422, 500)}
_ASK_ERROR_RESPONSES = _ERROR_RESPONSES
# Apply adds the mobile-mirroring outcomes (400 PROPOSAL_INVALID, 429
# agent cap) plus the desktop idempotency outcomes (400 invalid key,
# 409 reuse/unknown) and the revision check (428 missing, 409 stale).
_APPLY_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 428, 429, 500)

# Outbound text cap for composed answers (the coach composer joins up to
# four deterministic paragraphs; 2000 chars keeps every legitimate shape
# whole while bounding the wire).
_MAX_OUTBOUND_TEXT_LEN = 2000

# A question or a model answer about changing an entry. It is wide on purpose:
# the notice is always true, and a missing one can hide that nothing happened.
_ABOUT_A_CHANGE = re.compile(
    r"\b(?:add|log|logg|record|book|enter|creat|delet|remov|cancel|edit|updat"
    r"|renam|correct|chang|sav|mov|done|did it)(?:e|ed|es|ing|s)?\b", re.I)
_NOTHING_CHANGED = "No entry was changed."


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


class AskQuestionRequest(BaseModel):
    """One Ask question from the web client. Transport cap is generous;
    the sanitizer (not the transport) truncates — mobile semantics."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    # The last messages of the chat, only for a question that needs a model.
    history: list[ChatMessage] = Field(default_factory=list, max_length=4)


class AskChartRow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    label: str
    amount_eur: float


class AskChart(BaseModel):
    """A chart over the rows of the tool, checked by ai.charts. ``recipe``
    and ``limit`` are what POST /home/panels needs to save it."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["line", "bar", "pie"]
    title: str
    rows: list[AskChartRow]
    recipe: str | None = None
    limit: int | None = None


class AskToolCallView(BaseModel):
    """One executed read-only tool call with its sanitized result and the
    stable provenance shape (ai.orchestrator._normalize_provenance)."""

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    chart: AskChart | None = None


class ChangeField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    was: str | None = None  # the value before an edit, only if it changes


class AskChange(BaseModel):
    """A change that the model offers (ai.changes.describe_change). ``body``
    is the request that the page sends after the user confirms."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["add_expense", "update_expense", "delete_expense",
                    "add_income", "add_recurring_template",
                    "update_recurring_template", "delete_recurring_template"]
    title: str
    note: str | None = None
    id: str | None = None
    revision: str | None = None
    fields: list[ChangeField]
    body: dict[str, Any]


class AskResponse(BaseModel):
    """The pinned ask shape — mobile's keys, plus the desktop-only
    ``message`` (the helpful requires_local_model hint) and
    ``diagnostic`` (the orchestrator's composer note)."""

    model_config = ConfigDict(extra="forbid")

    answer: str | None = None
    tool_calls: list[AskToolCallView] = Field(default_factory=list)
    proposal: dict[str, Any] | None = None
    change: AskChange | None = None
    error: str | None = None
    diagnostic: str | None = None
    requires_local_model: bool = False
    message: str | None = None


class ApplyProposalRequest(BaseModel):
    """The phone-side confirmation body, field-for-field from api.py.
    Re-validated in services.budget_commands.apply_budget_proposal — the
    transmitted proposal is never trusted blindly."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    type: str = Field(max_length=80)
    category: str | None = Field(default=None, max_length=120)
    amount_eur: float | None = Field(default=None, allow_inf_nan=False)
    year: int | None = Field(default=None, ge=2000, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    confirmed: bool = False


class ApplyProposalResponse(BaseModel):
    """Mobile's apply keys, field-for-field."""

    model_config = ConfigDict(extra="forbid")

    applied: bool
    requires_confirmation: bool = False
    threshold_eur: float | None = None
    revision: int | None = None
    affected_ids: list[str] = Field(default_factory=list, max_length=10)


def _outbound_text(text: Any) -> str | None:
    """Last-line ai.safety pass over one outbound string: credentials/
    paths/emails redacted, newlines collapsed, length capped."""
    if text is None:
        return None
    flattened = sanitize_outbound_text(str(text))
    return sanitize_untrusted_text(flattened,
                                   max_len=_MAX_OUTBOUND_TEXT_LEN)


def _chart(call: dict[str, Any]) -> dict[str, Any] | None:
    from ai.charts import validate_chart_spec
    from services.dashboard_panels import panel_from_tool_call
    result = call.get("result")
    spec = result.get("_chart") if isinstance(result, dict) else None
    if not isinstance(spec, dict):
        return None
    chart = validate_chart_spec(spec, result.get("series") or spec.get("data") or [])
    if chart is None:
        return None
    panel = panel_from_tool_call(call) or {}
    return {"type": chart["type"], "title": chart["title"],
            "rows": [{"label": _outbound_text(row[chart["x"]]),
                      "amount_eur": row[chart["y"]]} for row in chart["data"]],
            "recipe": panel.get("recipe"), "limit": panel.get("limit")}


def _sanitize_ask_result(result: dict[str, Any]) -> dict[str, Any]:
    """Run every outbound surface of an ask result through ai.safety."""
    out = dict(result)
    for key in ("answer", "error", "diagnostic", "message"):
        if out.get(key) is not None:
            out[key] = _outbound_text(out[key])
    proposal = out.get("proposal")
    if isinstance(proposal, dict):
        cleaned = sanitize_tool_result(dict(proposal), external=False)
        if isinstance(cleaned.get("message"), str):
            cleaned["message"] = _outbound_text(cleaned["message"])
        out["proposal"] = cleaned
    tool_calls = []
    for call in out.get("tool_calls") or []:
        call = dict(call)
        call["chart"] = _chart(call)
        # A model writes the arguments, so they need the same pass.
        call["arguments"] = sanitize_tool_result(
            dict(call.get("arguments") or {}), external=False)
        if isinstance(call.get("result"), dict):
            call["result"] = sanitize_tool_result(call["result"],
                                                  external=False)
        if call.get("error") is not None:
            call["error"] = _outbound_text(call["error"])
        tool_calls.append(call)
    out["tool_calls"] = tool_calls
    return out


def _requires_local_model(message: str) -> dict[str, Any]:
    """The honest mobile-mirroring shape for a question that needs a model."""
    return {"answer": None, "tool_calls": [], "proposal": None,
            "error": None, "requires_local_model": True,
            "message": message}


def _no_provider_message() -> str:
    return ("No AI provider is configured. Common questions still work "
            "using deterministic finance services; for this question, "
            "configure a local model or an API provider in Settings → "
            "AI assistant.")


def _planner_turn(user_id: int, question: str,
                  history: list[ChatMessage]) -> dict[str, Any]:
    """Desktop delta: engage the full orchestrator ONLY when a provider is
    actually usable; otherwise return the honest mobile signal."""
    import llm
    from db import get_settings

    settings = get_settings(user_id) or {}
    provider = llm.resolve_provider(settings)
    if provider == "none":
        return _requires_local_model(_no_provider_message())
    if provider == "local":
        ready, diagnostic = llm.local_runtime_status(settings)
        if not ready:
            return _requires_local_model(
                "The local model runtime is not ready: "
                f"{diagnostic or 'unknown runtime error'} — fix it in "
                "Settings → AI assistant.")
    from ai.orchestrator import orchestrate
    from ai.tool_registry import MUTATION_TOOLS

    # A model must not write, not even with confirm=true: it only offers.
    # An earlier answer can hold data that an external provider must not get.
    result = dict(orchestrate(
        user_id, question, settings, offer_changes=True,
        history=[{"role": message.role, "content": _outbound_text(message.content)}
                 for message in history]))
    # The model writes the answer, so it can claim a change that never happened.
    answer = result.get("answer")
    if answer and not result.get("change") and (
            _ABOUT_A_CHANGE.search(f"{question} {answer}")
            or any(call["tool"] in MUTATION_TOOLS for call in result["tool_calls"])):
        result["answer"] = f"{_NOTHING_CHANGED} {answer}"
    return result


def register_ask_routes(
        api,
        current_user: Callable[..., dict[str, Any]] | None = None,
        require_csrf: Callable[..., dict[str, Any]] | None = None,
) -> None:
    # require_csrf is optional ONLY so read-only bare-app tests can keep a
    # one-argument registration; app.py passes the real CSRF guard (both
    # routes are POSTs — the safe desktop default).
    csrf_guard = require_csrf or current_user
    router = APIRouter(prefix="/api/web/v1", tags=["ask"])

    @router.post("/ask", response_model=AskResponse,
                 responses=_ASK_ERROR_RESPONSES)
    def ask_question(
        body: AskQuestionRequest,
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> AskResponse:
        from ai.orchestrator import try_deterministic
        from services.budget_commands import budget_target

        user_id = int(user["user_id"])
        # Deterministic-FIRST with inert settings — exactly the mobile call:
        # proposals and fast-route answers never touch a model.
        result = try_deterministic(user_id, body.question, settings={})
        if result is None:
            result = _planner_turn(user_id, body.question, body.history)
        change = result.pop("change", None)
        if change:
            shown = ", ".join(f"{field['label']} {field['value']}"
                              for field in change["fields"])
            result["answer"] = (f"{change['title']}: {shown}. "
                                "Nothing is saved until you confirm it.")
        sanitized = _sanitize_ask_result(dict(result))
        proposal = sanitized.get("proposal")
        if proposal and proposal.get("category"):
            # Added after the sanitizer, which redacts long hex strings.
            current, revision = budget_target(
                user_id, category=proposal["category"],
                year=proposal["year"], month=proposal["month"])
            proposal["current_eur"] = current
            proposal["revision"] = revision
        return AskResponse(
            answer=sanitized.get("answer"),
            tool_calls=sanitized.get("tool_calls") or [],
            proposal=sanitized.get("proposal"),
            # Not sanitized: the user must see exactly what is saved, and the
            # id and revision are long hex strings.
            change=change,
            error=sanitized.get("error"),
            diagnostic=sanitized.get("diagnostic"),
            requires_local_model=bool(sanitized.get("requires_local_model",
                                                   False)),
            message=sanitized.get("message"))

    @router.post("/ask/apply", response_model=ApplyProposalResponse,
                 responses=_APPLY_ERROR_RESPONSES)
    def apply_proposal(
        body: ApplyProposalRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        if_match: str | None = Header(default=None, alias="If-Match"),
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> ApplyProposalResponse:
        from services import budget_commands
        from services.commands import confirm_threshold_eur

        user_id = int(user["user_id"])
        if body.type != "budget_change":
            raise HTTPException(status_code=422, detail={
                "code": "UNSUPPORTED_PROPOSAL_TYPE",
                "message": "unsupported proposal type"})
        try:
            outcome = budget_commands.apply_budget_proposal(
                user_id, category=body.category, amount_eur=body.amount_eur,
                year=body.year, month=body.month, confirmed=body.confirmed,
                if_match=if_match, idempotency_key=idempotency_key)
        except budget_commands.BudgetCommandError as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc
        if outcome is None:
            return ApplyProposalResponse(
                applied=False, requires_confirmation=True,
                threshold_eur=confirm_threshold_eur(user_id))
        return ApplyProposalResponse(
            applied=True, revision=outcome.revision,
            affected_ids=list(outcome.affected_ids))

    api.include_router(router)
