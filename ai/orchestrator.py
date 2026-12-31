"""
ai/orchestrator.py — bounded orchestrator loop (Phase 3 A4/A5/A6/A7).

Flow:
  User question
    → safety sanitization
    → mutation proposal? (return proposal, no mutation)
    → deterministic fast-route?  YES → execute 1 tool with inferred args
                                NO  → planner loop (≤ MAX_TOOL_CALLS)
         → schema validation → execute read-only tool → loop
    → answer composer (LLM if available, else deterministic template)
    → provenance attached

No unconstrained ReAct. No direct SQL. No finance arithmetic in ai/.
All numbers come from services/finance_queries (via tool_registry).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any

from ai.router import (
    MAX_TOOL_CALLS,
    MAX_RESULT_ROWS,
    fast_route,
    parse_local_tool_json,
    validate_tool_call,
    infer_deterministic_args,
    repair_missing_dates,
)
from ai.schemas import AdvisorToolCall, AdvisorResponse
from ai.safety import (is_allowed_tool, sanitize_outbound_text, sanitize_tool_result,
                       sanitize_untrusted_text)
from ai import changes, prompts as P

log = logging.getLogger("ai.orchestrator")

_MODEL_NOT_LOADED = (
    "The local AI model could not be loaded, so it cannot answer this question. "
    "In Settings → AI assistant, check the model file or choose a smaller "
    "context size, then test it there. Common questions still work without it.")


def _get_provider(settings: dict):
    """Return provider instance or None if not configured."""
    try:
        from llm import resolve_provider

        provider = resolve_provider(settings)
        if provider == "local":
            from ai.providers.llama_cpp import LlamaCppProvider

            return LlamaCppProvider(settings)
        if provider == "api":
            # AI-04/#22: the persisted ai_api_kind column picks the adapter.
            # Legacy installs were backfilled once from the old URL sniff
            # (db._derive_ai_api_kind) — runtime sniffing is retired.
            kind = str(settings.get("ai_api_kind") or "").strip().lower()
            if kind == "anthropic":
                from ai.providers.anthropic import AnthropicProvider

                return AnthropicProvider(settings)
            if kind == "gemini":
                from ai.providers.gemini import GeminiProvider

                return GeminiProvider(settings)
            from ai.providers.openai_compatible import OpenAICompatibleProvider

            return OpenAICompatibleProvider(settings)
    except Exception as e:
        log.warning("provider resolution failed: %s", e)
    return None


def _external_provider(settings: dict) -> bool:
    """True when the resolved provider transmits prompts off-device (AI-01).

    Fail closed: if resolution errors or the provider kind is unknown, the
    payload is treated as external and gets full redaction. Only a resolved
    LOCAL (on-device) model may keep local context."""
    try:
        from llm import resolve_provider

        return resolve_provider(settings or {}) == "api"
    except Exception:
        return True


def _truncate_result(result: dict) -> dict:
    """Enforce MAX_RESULT_ROWS on any list fields in tool result."""
    if not isinstance(result, dict):
        return result
    for k, v in list(result.items()):
        if isinstance(v, list) and len(v) > MAX_RESULT_ROWS:
            result[k] = v[:MAX_RESULT_ROWS]
            prov = result.get("_provenance")
            if isinstance(prov, dict):
                prov["truncated"] = True
            result["_truncated"] = True
    return result


def _normalize_provenance(result: dict, tool: str) -> dict:
    """Give every registry result the UI's stable provenance shape."""
    provenance = dict(result.get("_provenance") or {})
    start, end = provenance.pop("period_start", None), provenance.pop("period_end", None)
    if start and end and not provenance.get("period"):
        provenance["period"] = f"{start}..{end}"
    provenance.setdefault("period", None)
    provenance.setdefault("previous_period", None)
    provenance.setdefault("row_count", 0)
    provenance.setdefault("filters", {})
    provenance.setdefault("currency_basis", "EUR")
    provenance.setdefault("calculation", tool)
    provenance.setdefault("truncated", bool(result.get("_truncated")))
    result["_provenance"] = provenance
    return result


def _execute_tool(tool: str, arguments: dict, user_id: int) -> tuple[dict | None, str | None]:
    """Execute a read-only finance tool. Returns (result, error)."""
    try:
        from ai.tool_registry import TOOLS
        from ai.safety import is_allowed_tool

        if not is_allowed_tool(tool):
            return None, f"tool not allowed: {tool}"
        fn = TOOLS.get(tool)
        if fn is None:
            return None, f"unknown tool: {tool}"
        # Cap list-size args
        if "limit" in arguments:
            try:
                arguments["limit"] = max(1, min(int(arguments["limit"]), MAX_RESULT_ROWS))
            except Exception:
                arguments["limit"] = 20
        if "n" in arguments:
            try:
                arguments["n"] = max(1, min(int(arguments["n"]), 20))
            except Exception:
                arguments["n"] = 5
        result = fn(user_id=user_id, **arguments)
        if not isinstance(result, dict):
            result = {"result": result, "_provenance": {"calculation": tool}}
        result = _normalize_provenance(_truncate_result(result), tool)
        return result, None
    except TypeError as e:
        return None, f"argument error for {tool}: {e}"
    except ValueError as e:
        return None, str(e)
    except Exception as e:
        log.warning("tool %s failed: %s", tool, e)
        return None, str(e)


# ── #26 E4: turn-scoped mutation offers ─────────────────────────────────────
# The tool wrappers hand real undo tokens here AFTER sanitization has run on
# what the MODEL sees; the UI (ask.py) reads these to render Undo cards.
import collections as _collections

_RECENT_MUTATIONS: dict[int, object] = {}   # user_id -> deque[maxlen=10]


def note_mutation(user_id: int, token_id: str, description: str,
                  forward_command: str, forward_args: dict) -> None:
    import time as _time
    dq = _RECENT_MUTATIONS.setdefault(
        int(user_id), _collections.deque(maxlen=10))
    dq.append({"token_id": str(token_id), "description": str(description),
               "forward_command": str(forward_command),
               "forward_args": dict(forward_args or {}),
               "ts": _time.time()})


def recent_mutations(user_id: int) -> list:
    return list(_RECENT_MUTATIONS.get(int(user_id)) or [])


def pop_mutation_offers(user_id: int) -> list:
    """Take (and clear) the newest mutation offers for the ask page."""
    dq = _RECENT_MUTATIONS.get(int(user_id))
    if not dq:
        return []
    out = list(dq)
    dq.clear()
    return out


def _amount_list(amounts: dict) -> str:
    return ", ".join(f"{name} €{value:.2f}" for name, value
                     in sorted(amounts.items(), key=lambda item: -item[1]))


def _goal_in_question(question: str, user_id: int) -> str:
    """The savings goal that the question names, or "" for all goals."""
    from services.finance_queries import get_savings_summary

    q = question.casefold()
    named = [goal["goal_name"] for goal in get_savings_summary(user_id)["goals"]
             if goal["goal_name"].strip() and re.search(
                 rf"(?<!\w){re.escape(goal['goal_name'].strip().casefold())}(?!\w)", q)]
    longest = max(named, key=len, default="")
    # "Trip Japan" also contains the goal "Trip". Two different goals mean all.
    return longest if all(name.strip().casefold() in longest.casefold() for name in named) else ""


def _deterministic_answer(tool: str, result: dict) -> str:
    """Fallback plain-text answer when LLM unavailable — no invented numbers."""
    prov = result.get("_provenance", {})
    calc = prov.get("calculation") or tool
    # Build summary from result keys
    if tool in ("aggregate_spending",) or "total_eur" in result:
        total = result.get("total_eur")
        prev = result.get("previous_eur")
        if total is not None and prev is not None:
            diff = result.get("difference_eur", 0)
            pct = result.get("change_pct_display")
            pct_s = f" ({pct:.1f}%)" if pct is not None else ""
            # Name the periods: the question can put the older one first.
            first, second = prov.get("period"), prov.get("previous_period")
            periods = (f" ({first.replace('..', ' to before ')})", f" ({second.replace('..', ' to before ')})") \
                if first and second else ("", "")
            return f"Total €{total:.2f}{periods[0]} vs €{prev:.2f}{periods[1]} — difference €{diff:.2f}{pct_s}. Based on {prov.get('row_count', '?')} transactions [{calc}]."
        if total is not None:
            return f"Total €{total:.2f} [{calc}]. {_amount_list(result.get('breakdown') or {})}".strip()
    if tool == "category_breakdown":
        breakdown = result.get("breakdown") or {}
        if not breakdown:
            return f"No expenses in this month [{calc}]."
        top = max(breakdown, key=breakdown.get)
        return (f"Biggest category: {top}, €{breakdown[top]:.2f} [{calc}]. "
                f"{_amount_list(breakdown)}")
    if tool == "merchant_breakdown":
        rows = {row["merchant"]: row["amount_eur"] for row in result.get("merchants") or []}
        return f"{_amount_list(rows) or 'No expenses in this month.'} [{calc}]"
    if tool == "search_transactions":
        rows = result.get("expenses") or []
        if not rows:
            return f"No matching expenses found [{calc}]."
        shown = "; ".join(f"{str(row.get('date'))[:10]} {row.get('description')} "
                          f"€{float(row.get('amount_eur') or 0):.2f}" for row in rows)
        total = sum(float(row.get("amount_eur") or 0) for row in rows)
        newest = "The newest " if result.get("_truncated") else ""
        return (f"{newest}{len(rows)} matching expense{'' if len(rows) == 1 else 's'} in all months, "
                f"€{total:.2f} in total [{calc}]: {shown}.")
    if tool == "cashflow_summary":
        return (f"{result.get('requested_month')}: income €{result.get('income_eur', 0):.2f}, "
                f"spent €{result.get('spent_eur', 0):.2f}, "
                f"net €{result.get('net_eur', 0):.2f} [{calc}].")
    if tool == "purchase_scenario":
        fits = "fits" if result.get("affordable_from_monthly_cashflow") else "does not fit"
        return (f"A purchase of €{result['purchase_eur']:.2f} {fits} into the income minus "
                f"spending of {result['month']} (€{result['projected_free_cash_before_purchase']:.2f}). "
                f"Savings: €{result['savings_balance_eur']:.2f} [{calc}].")
    if tool == "anomalies":
        rows = result.get("expenses") or []
        if not rows:
            return f"No unusual expenses found [{calc}]."
        shown = []
        for row in rows[:10]:
            text = (f"{str(row.get('date') or 'no date')[:10]} {row.get('description') or 'no description'} "
                    f"€{float(row.get('amount_eur') or 0):.2f}")
            # "unusual amount … (score …)" adds nothing to the answer.
            reason = next((r for r in row["reasons"] if not r.startswith("unusual")), None)
            shown.append(f"{text} ({reason})" if reason else text)
        return f"Unusual expenses, the most unusual first [{calc}]: {'; '.join(shown)}."
    if tool == "subscription_changes":
        rows = result.get("subscriptions") or []
        if not rows:
            return f"No regular payments found, so no price changes [{calc}]."
        # The records hold every regular payment, also those with the same price.
        changed = []
        for row in rows:
            if row["price_changed_on"]:
                old, new = (f"€{row[key]:.2f}" if row["price_currency"] == "EUR"
                            else f"{row[key]:.2f} {row['price_currency']}"
                            for key in ("old_median", "new_median"))
                changed.append(f"{row['description']} from {old} to {new} on {row['price_changed_on'][:10]}")
        varies = "A bill that varies is named only when it changes much more than usual."
        if not changed:
            return (f"No clear price change in {len(rows)} regular payment{'' if len(rows) == 1 else 's'}, "
                    f"looking at the last 12 payments of each [{calc}]. {varies}")
        return f"Price changes in the last 12 payments of each [{calc}]: {'; '.join(changed)}. {varies}"
    if tool == "budget_runway":
        total, left, days = result["total_budget_eur"], result["remaining_eur"], result["days_remaining"]
        if total <= 0:
            return f"No budget is set for this month [{calc}]."
        if left <= 0:
            return f"The budget is used up: €{result['spent_eur']:.2f} spent of €{total:.2f} [{calc}]."
        if days is None:
            return f"€{left:.2f} left of €{total:.2f}. There is no spending to estimate from yet [{calc}]."
        lasts = "less than one more day" if days == 0 else f"about {days} more day{'' if days == 1 else 's'}"
        return (f"€{left:.2f} left of €{total:.2f}. At your average spending since "
                f"{result['period_start']}, this lasts {lasts} [{calc}].")
    if tool == "project_savings":
        parts = []
        for goal in result["goals"]:
            text = f"{goal['goal_name']}: €{goal['current_balance']:.2f}"
            if goal["target"] <= 0:
                parts.append(f"{text} saved, no target is set")
                continue
            months = goal["months_to_goal"]
            if months is None:
                when = "not reached in the next 50 years at your recent deposits"
            elif months == 0:
                when = "goal reached"
            else:
                when = (f"reached in about {months} month{'' if months == 1 else 's'} "
                        f"({goal['projected_date'][:7]}) at your recent deposits")
            parts.append(f"{text} of €{goal['target']:.2f}, {when}")
        if not parts:
            name = prov.get("filters", {}).get("goal_name")
            return f"No savings goal{f' with the name {name}' if name else ''} found [{calc}]."
        return f"{'; '.join(parts)} [{calc}]."
    if tool == "loan_scenario":
        text = f"€{result['monthly_payment']:.2f} per month for {result['term_months']} months"
        if "monthly_with_extra" in result:
            text += (f". With €{result['extra_monthly_eur']:.2f} more per month: "
                     f"{result['months_needed_with_extra']} months and "
                     f"€{result['interest_saved_eur']:.2f} less interest")
        return f"{text} [{calc}]."
    if tool == "fun_money_status" and result["allowance_eur"] <= 0:
        return (f"No fun money allowance is set. You spent €{result['spent_eur']:.2f} "
                f"on fun categories this month [{calc}].")
    if tool == "fun_money_status":
        return (f"Fun money this month: €{result['left_eur']:.2f} left "
                f"(€{result['spent_eur']:.2f} of €{result['allowance_eur']:.2f} spent) [{calc}].")
    if tool == "budget_status":
        budgets = result.get("budgets") or {}
        if not budgets:
            return f"No category budgets for this month [{calc}]."
        rows = "; ".join(f"{name} €{row['actual_eur']:.2f} of €{row['budgeted_eur']:.2f}"
                         for name, row in budgets.items())
        return (f"€{result['remaining_eur']:.2f} left of €{result['total_budgeted_eur']:.2f} "
                f"in category budgets [{calc}]: {rows}.")
    if tool == "recurring_costs":
        return f"Recurring bills total €{result.get('monthly_total_eur', 0):.2f}/month [{calc}]."
    if tool == "savings_status":
        goals = {goal["goal_name"]: goal["balance_eur"] for goal in result.get("goals") or []}
        return f"Savings: €{result.get('total_balance_eur', 0):.2f} [{calc}]. {_amount_list(goals)}".strip()
    if tool == "debt_summary":
        return f"Debt: €{result.get('total_debt_eur', 0):.2f} total, €{result.get('monthly_payments_eur', 0):.2f}/month [{calc}]"
    if tool == "forecast":
        tot = result.get("total")
        if tot is None:
            return f"Forecast: not enough history ({result.get('history_months', 0)} months) — using fallback [{calc}]."
        return f"Forecast next month: €{tot:.2f} (range €{result.get('lower', 0):.2f}–€{result.get('upper', 0):.2f}) [{calc}]."
    if tool == "spending_series":
        rows = result.get("series") or []
        if rows:
            first, last = rows[0], rows[-1]
            return (f"Monthly spending from {first.get('month')} to "
                    f"{last.get('month')}: latest month €{last.get('amount_eur', 0):.2f} "
                    f"[{calc}] ({len(rows)} months).")
    return f"There is data for this question, but no text for it [{calc}]."


def _compose_answer(
    question: str,
    tool_calls: list[AdvisorToolCall],
    settings: dict,
) -> tuple[str | None, str]:
    """Try LLM answer composer; fall back to deterministic."""
    if not tool_calls:
        return None, "no tool results to compose answer from"
    # AI-01: pick the sanitizer mode from where the prompt is going BEFORE
    # serializing tool results — external providers get identifiers, account
    # metadata, local paths and emails removed; local models keep context.
    external = _external_provider(settings)
    # Build tool results block for prompt — aggregate, no raw row dump beyond caps
    blocks = []
    for tc in tool_calls:
        blocks.append(f"[{tc.tool}] arguments={json.dumps(tc.arguments, default=str)} result={json.dumps(sanitize_tool_result(tc.result, external=external), default=str)[:2000]}")
    tool_block = "\n".join(blocks)

    provider = _get_provider(settings)
    if provider is not None:
        try:
            from ai.providers.base import GenerationRequest

            system = P.ADVISOR_SYSTEM
            user = f"QUESTION:\n{question}\n\nTOOL RESULTS:\n{tool_block}\n\nAnswer now."
            req = GenerationRequest(system=system, user=user, max_tokens=300)
            res = provider.generate(req)
            if res.text and res.text.strip():
                # Safety: ensure response doesn't contain hallucinated SQL patterns
                from ai.safety import validate_no_sql

                ok, _ = validate_no_sql(res.text)
                if ok:
                    return res.text.strip(), ""
        except Exception as e:
            log.warning("answer composer failed: %s", e)
    # Deterministic fallback: join per-tool deterministic answers
    parts = []
    for tc in tool_calls:
        if tc.error:
            parts.append(f"[{tc.tool}] error: {tc.error}")
        elif tc.result:
            # Names and descriptions are stored data: keep each answer on one line.
            parts.append(sanitize_untrusted_text(
                _deterministic_answer(tc.tool, tc.result), max_len=4000))
    return "\n".join(parts) if parts else None, "deterministic fallback"


def try_deterministic(user_id: int, question: str,
                      settings: dict | None = None) -> dict | None:
    """Deterministic-only advisor surface for API/mobile callers (Phase 3).

    Runs exactly what runs without the local LLM: sanitization, the A7
    mutation-proposal gate, and fast-route tool execution. Returns None
    when the question would need the planner so remote callers get a clean
    "ask on desktop / configure a provider" signal instead of a slow model
    round-trip.
    """
    from ai.safety import sanitize_question, check_mutation_proposal

    q = sanitize_question(question or "")
    if not q or not q.strip():
        return {"answer": None, "error": "Empty question.", "tool_calls": []}

    proposal = check_mutation_proposal(q, user_id)
    if proposal is not None:
        return {
            "answer": proposal.get(
                "message", "Proposed change requires confirmation."),
            "tool_calls": [],
            "proposal": None if proposal["type"] == "clarification" else proposal,
            "error": None,
        }

    if fast_route(q) is not None:
        # The fast branch inside orchestrate never reaches the planner;
        # empty settings keep any provider lookup inert.
        return orchestrate(user_id, q, settings or {})

    return None


def orchestrate(
    user_id: int,
    question: str,
    settings: dict,
    history: list | None = None,
    read_only: bool = False,
    offer_changes: bool = False,
) -> dict:
    """Run one advisor turn. Returns {answer, tool_calls, error, diagnostic, proposal}.

    With ``read_only`` the planner cannot run a mutation tool, whatever
    arguments the model sends. With ``offer_changes`` a mutation tool never
    runs either: whatever the amount, the turn ends with a ``change`` for the
    user to confirm in the app (ai.changes)."""
    from ai.safety import sanitize_question, check_mutation_proposal

    q_raw = question or ""
    q = sanitize_question(q_raw)
    if not q or not q.strip():
        return {"answer": None, "error": "Empty question.", "tool_calls": []}

    # A7 — mutation proposal: never executed by the model
    proposal = check_mutation_proposal(q, user_id)
    if proposal is not None:
        return {
            "answer": proposal.get("message", "Proposed change requires confirmation."),
            "tool_calls": [],
            "proposal": None if proposal["type"] == "clarification" else proposal,
            "error": None,
        }

    today = date.today()
    tool_calls: list[AdvisorToolCall] = []

    # ── Deterministic fast-route ───────────────────────────────────────
    fast = fast_route(q)
    if fast is not None:
        try:
            from ai.tool_registry import TOOLS

            if fast == "__series__":
                # AI-04: chart answers — canonical series + validated spec.
                # The model is not involved in the data path at all.
                args = {"months": 12}
                result, exec_err = _execute_tool("spending_series", args, user_id)
                tc = AdvisorToolCall(tool="spending_series", arguments=args,
                                     result=result or {}, error=exec_err)
                tool_calls.append(tc)
                if exec_err:
                    return {"answer": None, "error": exec_err,
                            "tool_calls": [tc.__dict__]}
                try:
                    from ai.charts import validate_chart_spec
                    spec = validate_chart_spec(
                        {"type": "line", "title": "Spending by month",
                         "x": "month", "y": "amount_eur"},
                        (result or {}).get("series") or [])
                    if spec is not None:
                        result["_chart"] = spec   # validated: UI renders it
                except Exception as ce:
                    log.warning("chart spec validation failed: %s", ce)
                answer, diag = _compose_answer(q, tool_calls, settings)
                return {"answer": answer,
                        "tool_calls": [tc.__dict__ for tc in tool_calls],
                        "error": None if answer else
                        "The advisor could not compose a spending-series answer.",
                        "diagnostic": diag}

            if fast == "__coach__":
                # Deterministic signals; the model only explains these results.
                coach_tools = [
                    ("cashflow_summary", infer_deterministic_args("cashflow_summary", q, today)),
                    ("budget_status", infer_deterministic_args("budget_status", q, today)),
                    ("recurring_costs", {}),
                    ("savings_status", {}),
                ]
                for tool, args in coach_tools:
                    result, exec_err = _execute_tool(tool, args, user_id)
                    tool_calls.append(AdvisorToolCall(tool=tool, arguments=args,
                                                      result=result or {}, error=exec_err))
                answer, diag = _compose_answer(q, tool_calls, settings)
                return {"answer": answer, "tool_calls": [tc.__dict__ for tc in tool_calls],
                        "error": None if answer else "The advisor could not compose a financial-health summary.",
                        "diagnostic": diag}

            if fast in TOOLS:
                args = infer_deterministic_args(fast, q, today)
                if fast == "project_savings":
                    args["goal_name"] = _goal_in_question(q, user_id)
                # Validate before execution
                ok, err = validate_tool_call(fast, args)
                if not ok:
                    return {"answer": None, "error": err, "tool_calls": []}
                result, exec_err = _execute_tool(fast, args, user_id)
                tc = AdvisorToolCall(tool=fast, arguments=args, result=result or {}, error=exec_err)
                tool_calls.append(tc)
                if exec_err:
                    return {"answer": None, "error": exec_err, "tool_calls": [tc.__dict__]}
                # AI-04 extension: breakdown questions get a validated chart
                # built from their own canonical rows (never model numbers).
                try:
                    from ai.charts import breakdown_chart, merchants_chart

                    chart = None
                    if fast == "category_breakdown":
                        chart = breakdown_chart((result or {}).get("breakdown"))
                    elif fast == "merchant_breakdown":
                        chart = merchants_chart((result or {}).get("merchants") or [])
                    if chart:
                        result["_chart"] = chart
                except Exception as ce:
                    log.warning("breakdown chart attach failed: %s", ce)
                answer, diag = _compose_answer(q, tool_calls, settings)
                return {
                    "answer": answer,
                    "tool_calls": [tc.__dict__ for tc in tool_calls],
                    "error": None,
                    "diagnostic": diag,
                }
        except Exception as e:
            log.warning("fast-route failed: %s", e)
            # fall through to planner

    # ── Planner loop (LLM) ─────────────────────────────────────────────
    provider = _get_provider(settings)
    if provider is None:
        # No LLM — if no fast-route matched, we cannot plan. Try a heuristic
        # fallback: if question looks like a finance question, try aggregate_spending
        # for current month as a graceful degradation.
        if not tool_calls:
            return {
                "answer": None,
                "error": "No deterministic route matched and no AI provider is configured. Try: How much did I spend this month? Or configure a provider in Settings → AI assistant.",
                "tool_calls": [],
                "diagnostic": "no provider, no fast-route",
            }

    # Planner iterations bounded by MAX_TOOL_CALLS
    external = _external_provider(settings)  # AI-01 sanitizer mode
    executed_mutations: list = []             # #26 E4: undo offers for the UI
    system = P.PLANNER_SYSTEM + (changes.CHANGE_INSTRUCTIONS if offer_changes else "")
    grammar = P.planner_grammar(offer_changes)
    for iteration in range(MAX_TOOL_CALLS):
        # Build planner prompt with context so far
        prior_results = ""
        if offer_changes:
            prior_results, refs = changes.planner_results(tool_calls, external)
        elif tool_calls:
            prior_results = "\nPRIOR TOOL RESULTS:\n" + "\n".join(
                f"- {tc.tool}({json.dumps(tc.arguments, default=str)}) -> {json.dumps(sanitize_tool_result(tc.result, external=external), default=str)[:800]}"
                for tc in tool_calls
            )
        hist_block = ""
        if history:
            turns = []
            for h in history[-4:]:
                if isinstance(h, dict):
                    role = str(h.get("role", "user"))
                    content = str(h.get("content", ""))[:200].replace("\n", " ")
                    turns.append(f"{role}: {content}")
            if turns:
                hist_block = "CHAT HISTORY:\n" + "\n".join(turns) + "\n"

        try:
            from ai.providers.base import GenerationRequest
            from ai.router import parse_local_tool_json
            from ai.tool_registry import MUTATION_TOOLS

            planner_user = P.planner_user_prompt(q, today, hist_block, prior_results,
                                                 offer_changes)
            req = GenerationRequest(system=system, user=planner_user,
                                    max_tokens=256, wants_json=True, json_grammar=grammar)
            res = provider.generate(req)
            if res.too_long and hist_block:
                req.user = P.planner_user_prompt(q, today, "", prior_results, offer_changes)
                res = provider.generate(req)
            text = (res.text or "").strip()
            if not text:
                if res.diagnostic and not tool_calls:
                    # Another wording of the question cannot help. The reason of a
                    # failed load holds the path of the file, so it stays in Settings.
                    return {"answer": None, "tool_calls": [],
                            "error": (_MODEL_NOT_LOADED if res.load_failed
                                      else sanitize_outbound_text(res.diagnostic))}
                break

            # Allow planner to signal it is ready to answer
            obj_probe = None
            try:
                import json as _j

                obj_probe = _j.loads(text.strip())
                if isinstance(obj_probe, dict) and obj_probe.get("tool") == "__answer__":
                    break
            except Exception:
                pass

            parsed = parse_local_tool_json(text)
            if parsed is None:
                # One repair attempt — with full context: original question,
                # tool schema, previous output (AI-02).
                repair_req = GenerationRequest(
                    system=system,
                    user=P.repair_prompt(q, text),
                    max_tokens=256, wants_json=True, json_grammar=grammar,
                )
                repair_res = provider.generate(repair_req)
                parsed = parse_local_tool_json((repair_res.text or "").strip())
                if parsed is None:
                    log.warning("planner produced invalid JSON twice, stopping")
                    break

            tool = parsed["tool"]
            args = parsed.get("arguments", {})
            if offer_changes and tool in MUTATION_TOOLS:
                if any(tc.tool == tool and tc.arguments == args for tc in tool_calls):
                    break
                try:
                    if not is_allowed_tool(tool):
                        raise ValueError(f"tool not allowed: {tool}")
                    change = changes.describe_change(user_id, tool, args, refs)
                except ValueError as exc:
                    # The next iteration shows the reason to the planner.
                    tool_calls.append(AdvisorToolCall(
                        tool=tool, arguments=args, result={"error": str(exc)},
                        error=str(exc)))
                    continue
                return {"answer": None, "error": None, "change": change,
                        "tool_calls": [tc.__dict__ for tc in tool_calls]}
            # AI-02: deterministic repair FIRST — fill missing year/month
            # from the question/current date and coerce numeric strings.
            # Ambiguous periods (two different months named) become a clear
            # clarification instead of a guess.
            args, ambiguous = repair_missing_dates(tool, args, q, today)
            if ambiguous and not args.get("start_a"):
                return {
                    "answer": ("Which month do you mean? Your question names "
                               "more than one month — please name a single "
                               "month (e.g. \"in March\") or say \"this "
                               "month\" / \"last month\"."),
                    "tool_calls": [],
                    "error": None,
                    "diagnostic": "planner clarification: ambiguous period",
                }
            ok, err = validate_tool_call(tool, args)
            if not ok:
                schema_text = ""
                try:
                    from ai.tool_registry import TOOL_SCHEMAS
                    schema_text = json.dumps(TOOL_SCHEMAS.get(tool) or {},
                                             default=str)[:600]
                except Exception:
                    pass
                repair_req = GenerationRequest(
                    system=system,
                    user=P.repair_prompt(q, text, error=err,
                                         schema_text=schema_text),
                    max_tokens=256, wants_json=True, json_grammar=grammar,
                )
                repaired = parse_local_tool_json(
                    (provider.generate(repair_req).text or "").strip())
                if repaired is not None:
                    r_tool = repaired["tool"]
                    # Deterministic repair applies to model-repaired args too.
                    r_args, _amb = repair_missing_dates(
                        r_tool, repaired.get("arguments", {}), q, today)
                    ok2, err2 = validate_tool_call(r_tool, r_args)
                    if ok2:
                        tool, args, ok, err = r_tool, r_args, True, None
                if not ok:
                    log.warning("planner args invalid after repair: %s", err)
                    return {
                        "answer": (f"I couldn't work out the details for "
                                   f"that question ({err}). Try naming one "
                                   f"month and rephrasing, e.g. \"How much "
                                   f"did I spend on groceries in March?\""),
                        "tool_calls": [],
                        "error": None,
                        "diagnostic": "planner clarification: unresolved arguments",
                    }

            # Only the user may confirm, with the button that calls
            # tool_registry.execute_confirmed_mutation (NJO-28).
            args.pop("confirm", None)

            # Deduplicate: don't call same tool with same args twice
            if any(tc.tool == tool and tc.arguments == args for tc in tool_calls):
                break

            # An offered change has returned above; a repair can still name one.
            if (read_only or offer_changes) and tool in MUTATION_TOOLS:
                result, exec_err = None, f"tool not allowed: {tool}"
            else:
                result, exec_err = _execute_tool(tool, args, user_id)
            tc = AdvisorToolCall(tool=tool, arguments=args, result=result or {}, error=exec_err)
            tool_calls.append(tc)
            if exec_err:
                # Tool error is feedback to planner — allow one more iteration
                continue
            # #26 E3/E4: surface mutation outcomes to the UI layer.
            if isinstance(result, dict) and result.get("needs_confirmation"):
                return {
                    "answer": None,
                    "tool_calls": [tc.__dict__ for tc in tool_calls],
                    "error": None,
                    "mutation_confirm": {
                        "command": result.get("command"),
                        "args": result.get("args") or {},
                        "preview": result.get("preview") or {},
                    },
                }
            if isinstance(result, dict) and result.get("changed"):
                executed_mutations.append({
                    "tool": tool,
                    "token_id": result.get("undo_token"),
                    "undo_description": result.get("undo_description") or "",
                    "stored": result.get("stored") or {},
                })
            # Heuristic: after 1-2 successful calls, we have enough to answer.
            # For describe/diagnose we often need 1; for plan/coach maybe 2-3.
            # Let planner decide on next iteration whether to call again.
            if len(tool_calls) >= 2:
                # Peek if planner still wants to call more — we enforce cap via loop
                pass
        except Exception as e:
            log.warning("planner iteration %d failed: %s", iteration, e)
            break

    if not tool_calls:
        return {
            "answer": None,
            "error": "The planner could not produce a valid tool call. Try rephrasing your question.",
            "tool_calls": [],
        }

    answer, diag = _compose_answer(q, tool_calls, settings)
    err = None
    if not answer:
        err = "The assistant could not compose an answer from the tool results."
    return {
        "answer": answer,
        "tool_calls": [tc.__dict__ for tc in tool_calls],
        "mutations": executed_mutations,
        "error": err,
        "diagnostic": diag,
    }
