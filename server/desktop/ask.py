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
* Apply mirrors api.py apply EXACTLY: the rolling-24h agent cap (429
  AGENT_MUTATION_RATE_LIMITED), budget_change-only (422
  UNSUPPORTED_PROPOSAL_TYPE), the confirm-threshold gate (200
  requires_confirmation with threshold_eur), full server-side
  re-validation in services.commands.set_budget (CommandError -> 400
  PROPOSAL_INVALID), and the agent-mutation counter tick after each real
  application. The proposal is never trusted blindly; set_budget
  re-validates every field and the write lands in ONE audited command.

DESKTOP DELTAS from the mobile wire (each deliberate):

1. Provider policy. Mobile answers deterministically or points at the
   desktop. The desktop IS the desktop: when the deterministic surface
   cannot answer and a provider is actually usable from the user's stored
   AI settings, the full bounded orchestrator (``orchestrate``) answers —
   legacy-parity with app_pages/ask.py, which has always allowed API
   providers, and consistent with the Wave 8-B disclosure posture: the
   Ask page carries the verbatim W8-B copy about what reaches an external
   provider, and the AI-01 sanitizer modes are provider-aware INSIDE the
   orchestrator (external prompts carry redacted aggregates only). A
   LOCAL provider counts as usable only when ``llm.local_runtime_status``
   is ready; anything else reports ``requires_local_model=true`` honestly.
2. Idempotency law. The apply mutation accepts an OPTIONAL
   Idempotency-Key honored through the ONE shared durable-idempotency
   engine (services/idempotency.py, the settings/budgets family engine:
   SEPARATE_TXN claim + release-on-failure, amounts hashed
   ``allow_nan=False``). The execute step is the OWNING command service
   (services.commands.set_budget) plus its counter tick — both run only
   on a fresh attempt, so a keyed retry replays byte-identically without
   a second write or a second tick; key reuse with a different payload is
   409 IDEMPOTENCY_KEY_REUSED; a crash-window claim replays as 409
   IDEMPOTENCY_UNKNOWN_OUTCOME — never a fabricated success.
3. CSRF. Both routes are POSTs and take the desktop family CSRF guard
   (``require_csrf``): session-cookie callers present X-CSRF-Token,
   pure-bearer callers (the mobile-style path) are accepted without a
   cookie. Auth+CSRF on every desktop POST is the safe default.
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
layer api.py calls. Apply delegates to services.commands (the owning
command service); the idempotency claim rides the shared engine, whose
only persistence is through the existing db helpers.
"""

from __future__ import annotations

from typing import Any, Callable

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
# 409 reuse/unknown).
_APPLY_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 422, 429, 500)

# Outbound text cap for composed answers (the coach composer joins up to
# four deterministic paragraphs; 2000 chars keeps every legitimate shape
# whole while bounding the wire).
_MAX_OUTBOUND_TEXT_LEN = 2000

_APPLY_OPERATION = "ask.proposal_apply"


class AskQuestionRequest(BaseModel):
    """One Ask question from the web client. Transport cap is generous;
    the sanitizer (not the transport) truncates — mobile semantics."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)


class AskToolCallView(BaseModel):
    """One executed read-only tool call with its sanitized result and the
    stable provenance shape (ai.orchestrator._normalize_provenance)."""

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class AskResponse(BaseModel):
    """The pinned ask shape — mobile's keys, plus the desktop-only
    ``message`` (the helpful requires_local_model hint) and
    ``diagnostic`` (the orchestrator's composer note)."""

    model_config = ConfigDict(extra="forbid")

    answer: str | None = None
    tool_calls: list[AskToolCallView] = Field(default_factory=list)
    proposal: dict[str, Any] | None = None
    error: str | None = None
    diagnostic: str | None = None
    requires_local_model: bool = False
    message: str | None = None


class ApplyProposalRequest(BaseModel):
    """The phone-side confirmation body, field-for-field from api.py.
    Re-validated server-side via services.commands.set_budget — the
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


# ── Typed idempotency outcomes (the ErrorMap factories) ─────────────────────

class _KeyReused(Exception):
    """Same Idempotency-Key, different payload — 409 IDEMPOTENCY_KEY_REUSED."""


class _KeyInvalid(Exception):
    """Malformed Idempotency-Key — 400 IDEMPOTENCY_KEY_INVALID."""


class _UnknownOutcome(Exception):
    """A claim with no decodable stored result — 409
    IDEMPOTENCY_UNKNOWN_OUTCOME (verify the budget, retry with a NEW key)."""


def _session_factory():
    """Transactional session (db.get_session commits on clean exit) — the
    engine's only sanctioned session source."""
    from db import get_session
    return get_session()


def _engine():
    """The shared durable-idempotency engine bound to the ask-apply scope
    (SEPARATE_TXN claim + release-on-failure: the underlying write is
    db.add_budget, an upsert-by-scope that cannot double-write, so a
    failed attempt is burn-safe — the budgets family policy)."""
    from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                      ReleasePolicy)
    return IdempotencyEngine(
        operation=_APPLY_OPERATION,
        errors=ErrorMap(
            on_conflict=lambda exc: _KeyReused(str(exc)),
            on_invalid=lambda exc: _KeyInvalid(str(exc)),
            on_unknown=lambda exc: _UnknownOutcome(
                "The outcome of a previous attempt with this Idempotency-Key "
                "is unknown — verify your budgets, then retry with a NEW "
                "key."),
        ),
        mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE,
        hash_allow_nan=False,
        session_factory=_session_factory,
    )


def _outbound_text(text: Any) -> str | None:
    """Last-line ai.safety pass over one outbound string: credentials/
    paths/emails redacted, newlines collapsed, length capped."""
    if text is None:
        return None
    flattened = sanitize_outbound_text(str(text))
    return sanitize_untrusted_text(flattened,
                                   max_len=_MAX_OUTBOUND_TEXT_LEN)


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


def _planner_turn(user_id: int, question: str) -> dict[str, Any]:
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

    return dict(orchestrate(user_id, question, settings))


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

        user_id = int(user["user_id"])
        # Deterministic-FIRST with inert settings — exactly the mobile call:
        # proposals and fast-route answers never touch a model.
        result = try_deterministic(user_id, body.question, settings={})
        if result is None:
            result = _planner_turn(user_id, body.question)
        sanitized = _sanitize_ask_result(dict(result))
        return AskResponse(
            answer=sanitized.get("answer"),
            tool_calls=sanitized.get("tool_calls") or [],
            proposal=sanitized.get("proposal"),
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
        user: dict[str, Any] = Depends(csrf_guard),
    ) -> ApplyProposalResponse:
        from services import commands as _cmd
        from services.idempotency import run_idempotent

        user_id = int(user["user_id"])
        # Mobile order, mirrored exactly: cap -> type gate -> threshold gate
        # -> owning-command write (+ counter tick) -> applied response.
        if _cmd.mutation_rate_limited(user_id):
            raise HTTPException(status_code=429, detail={
                "code": "AGENT_MUTATION_RATE_LIMITED",
                "message": (f"agent mutation cap reached "
                            f"({_cmd.MAX_AGENT_MUTATIONS_PER_DAY}/24h)")})
        if body.type != "budget_change":
            raise HTTPException(status_code=422, detail={
                "code": "UNSUPPORTED_PROPOSAL_TYPE",
                "message": "unsupported proposal type"})
        amount = float(body.amount_eur or 0)
        if not body.confirmed and _cmd.mutation_requires_confirmation(
                user_id, amount):
            return ApplyProposalResponse(
                applied=False, requires_confirmation=True,
                threshold_eur=_cmd.confirm_threshold_eur(user_id))
        proposal_payload = {
            "type": body.type, "category": body.category,
            "amount_eur": body.amount_eur, "year": body.year,
            "month": body.month, "confirmed": body.confirmed,
        }

        def _execute(_validated: Any):
            result = _cmd.set_budget(user_id, str(body.category or ""),
                                     amount, year=body.year, month=body.month)
            # Mobile records the agent mutation after the write; inside the
            # engine's execute step it ticks exactly once per key (replays
            # never re-enter execute).
            _cmd.record_agent_mutation(user_id)
            return result

        def _outcome(result: Any) -> tuple[Any, dict]:
            return result, {"changed": bool(result.changed),
                            "revision": result.revision,
                            "affected_ids": list(result.affected_ids)}

        try:
            result = run_idempotent(
                _engine(), user_id, proposal_payload, idempotency_key,
                execute=_execute, outcome=_outcome)
        except _cmd.IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail={
                "code": "IDEMPOTENCY_KEY_REUSED",
                "message": "Idempotency key reused with a different payload",
            }) from exc
        except (_KeyReused, _UnknownOutcome) as exc:
            code = ("IDEMPOTENCY_KEY_REUSED"
                    if isinstance(exc, _KeyReused)
                    else "IDEMPOTENCY_UNKNOWN_OUTCOME")
            raise HTTPException(status_code=409, detail={
                "code": code, "message": str(exc)}) from exc
        except _KeyInvalid as exc:
            raise HTTPException(status_code=400, detail={
                "code": "IDEMPOTENCY_KEY_INVALID",
                "message": str(exc)}) from exc
        except _cmd.CommandError as exc:
            raise HTTPException(status_code=400, detail={
                "code": "PROPOSAL_INVALID", "message": str(exc)}) from exc
        return ApplyProposalResponse(
            applied=True, requires_confirmation=False,
            revision=result.revision,
            affected_ids=list(result.affected_ids)[:10])

    api.include_router(router)
