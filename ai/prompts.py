"""ai/prompts.py — advisor prompts (Phase 3 A3/A5/A6)."""

# System prompt for final answer composition — the LLM must use ONLY tool numbers.
ADVISOR_SYSTEM = (
    "You are a helpful financial advisor for the user's OWN data. "
    "Use ONLY the numbers in the TOOL RESULTS block — never invent figures, "
    "never guess, never use markdown tables. Answer in 1-4 plain sentences, "
    "second person, neutral tone. If the tool results cannot answer the "
    "question, say exactly that and suggest what other data might help. "
    "For a percentage change, use change_pct_display and not change_pct. "
    "Cite provenance when present (period, row count). When a TOOL RESULTS block includes a validated chart spec (_chart), the chart is rendered below the answer automatically as the chart below — never claim you cannot create or show plots or images."
)

# Planner system — constrains local Gemma 1B to output ONLY JSON {tool, arguments}
PLANNER_SYSTEM = (
    "You are a finance tool planner. Output ONLY a single JSON object with "
    "keys 'tool' and 'arguments'. No prose, no markdown, no explanation. "
    "Example: {\"tool\": \"compare_periods\", \"arguments\": {\"start_a\": \"2026-06-01\", \"end_a\": \"2026-07-01\", \"start_b\": \"2025-06-01\", \"end_b\": \"2025-07-01\"}} "
    "Available tools: search_transactions, aggregate_spending, compare_periods, "
    "category_breakdown, merchant_breakdown, budget_status, budget_runway, "
    "cashflow_summary, savings_status, project_savings, debt_summary, "
    "loan_scenario, recurring_costs, subscription_changes, anomalies, forecast, purchase_scenario. "
    "Use the arguments schema exactly. Dates are YYYY-MM-DD; compare_periods end dates are exclusive. Year/month are integers."
)

ANSWER_SYSTEM = ADVISOR_SYSTEM

# Repair prompt when planner output was invalid
REPAIR_INSTRUCTION = (
    "Your previous output was not valid JSON or used an unknown tool/argument. "
    "Output ONLY a single JSON object {\"tool\": \"...\", \"arguments\": {...}} "
    "with a valid tool name and required arguments. No extra text."
)


def repair_prompt(question: str, previous_output: str,
                  error: str | None = None, schema_text: str = "") -> str:
    """AI-02: full repair context — original question, the target tool's
    schema, the validation error and the previous output — so one bounded
    repair attempt has everything needed to succeed deterministically."""
    parts = [REPAIR_INSTRUCTION]
    if error:
        parts.append(f"Validation error: {error}")
    if schema_text:
        parts.append(f"Argument schema:\n{schema_text}")
    parts.append(f"Original question: {question}")
    parts.append(f"Your previous output:\n{previous_output[:500]}")
    return "\n".join(parts)


def _planner_tools(offer_changes: bool) -> list[tuple[str, dict]]:
    """The tools of the planner by name. ``offer_changes`` gives the mutation
    tools the arguments of ai.changes."""
    from ai.tool_registry import MUTATION_TOOLS, TOOL_SCHEMAS
    if offer_changes:
        from ai.changes import CHANGE_SCHEMAS
        TOOL_SCHEMAS = {**{name: spec for name, spec in TOOL_SCHEMAS.items()
                           if name not in MUTATION_TOOLS}, **CHANGE_SCHEMAS}
    return sorted(TOOL_SCHEMAS.items())


# Grammar (GBNF of llama.cpp) for the values of a planner answer.
_VALUE_RULES = r"""
ws ::= | " " | "\n" [ \t]{0,20}
char ::= [^"\\\x7F\x00-\x1F] | "\\" (["\\/bfnrt] | "u" [0-9a-fA-F]{4})
text ::= "\"" char{0,200} "\""
notes ::= "\"" char{0,500} "\""
integer ::= "-"? ("0" | [1-9] [0-9]{0,8})
number ::= "-"? ("0" | [1-9] [0-9]{0,11}) ("." [0-9]{1,6})?
date ::= "\"" [0-9]{4} "-" [0-9]{2} "-" [0-9]{2} "\""
boolean ::= "true" | "false"
field ::= text ws ":" ws (text | number | boolean | "null")
fields ::= "{" ws (field (ws "," ws field){0,9})? ws "}"
"""
# Value rule of each planner argument; every other argument is a text.
_ARGUMENT_RULES = {
    **dict.fromkeys(("year", "month", "n", "limit", "months", "term_months", "due_day"), "integer"),
    **dict.fromkeys(("total_budget_eur", "principal_eur", "annual_rate_pct", "extra_monthly_eur",
                     "purchase_eur", "multiplier", "amount", "amount_eur"), "number"),
    **dict.fromkeys(("start_a", "end_a", "start_b", "end_b", "period_start", "date"), "date"),
    "notes": "notes", "dry_run": "boolean", "updates": "fields",
}


def planner_grammar(offer_changes: bool = False) -> str:
    """Grammar of one planner answer: a tool call or ``__answer__``.

    The arguments can come in any order and none is required, unlike with a
    JSON schema in llama.cpp. A model that must write a month or a rate
    invents one, and one that writes the date first could not add a category
    any more. validate_tool_call and ai.changes check what is missing."""
    calls, rules = [r'"\"__answer__\""'], []
    for name, spec in _planner_tools(offer_changes):
        arguments = [*spec["required"], *spec["optional"]]
        call = rf'"\"{name}\"" ws "," ws "\"arguments\"" ws ":" ws "{{" ws '
        if arguments:
            rule = name.replace("_", "-") + "-argument"
            call += rf'({rule} (ws "," ws {rule}){{0,{len(arguments) - 1}}})? ws '
            values = {argument: _ARGUMENT_RULES.get(argument, "text") for argument in arguments}
            # null leaves an optional argument out, as "category": null for all.
            values.update({argument: f'({values[argument]} | "null")' for argument in spec["optional"]})
            rules.append(f"{rule} ::= " + " | ".join(
                rf'"\"{argument}\"" ws ":" ws {value}' for argument, value in values.items()))
        calls.append(call + '"}"')
    return "\n".join([r'root ::= "{" ws "\"tool\"" ws ":" ws (' + " | ".join(calls) + ') ws "}"',
                      *rules]) + _VALUE_RULES


def planner_tool_reference(offer_changes: bool = False) -> str:
    """Compact per-tool argument reference rendered into the planner prompt so
    small models stop guessing argument names."""
    try:
        tools = _planner_tools(offer_changes)
    except Exception:
        return ""
    lines = []
    for name, spec in tools:
        req = list(spec.get("required", []))
        opt = list(spec.get("optional", []))
        parts = req + ([f"optional: {', '.join(opt)}"] if opt else [])
        lines.append(f"{name}({', '.join(parts)})" if parts else f"{name}()")
    return "\n".join(lines)


def planner_user_prompt(question: str, today, history_block: str = "",
                        prior_results: str = "",
                        offer_changes: bool = False) -> str:
    """Full planner user turn: date anchor + question + schemas + prior calls.

    The Today line lets tiny local models resolve "this month" instead of
    guessing a year/month; schemas remove argument-name hallucinations."""
    schema_block = planner_tool_reference(offer_changes)
    parts = [f"Today is {today.isoformat()}."]
    if history_block:
        parts.append(history_block.rstrip())
    parts.append(f"QUESTION: {question}")
    if prior_results:
        parts.append(prior_results.rstrip())
    if schema_block:
        parts.append(f"TOOL ARGUMENT SCHEMAS:\n{schema_block}")
    parts.append(
        'Output ONLY the next JSON tool call {"tool": "...", '
        '"arguments": {...}} or, if you have enough information to answer, '
        'output {"tool": "__answer__"}.'
    )
    return "\n".join(parts)


# Deterministic template when LLM is unavailable or fails
DETERMINISTIC_ANSWER_TEMPLATE = (
    "Based on your data ({calculation}): {summary}"
)

PROMPTS = {
    "advisor_system": ADVISOR_SYSTEM,
    "planner_system": PLANNER_SYSTEM,
    "answer_system": ANSWER_SYSTEM,
    "repair": REPAIR_INSTRUCTION,
}

# Legacy keys for llm.py callers (not used by orchestrator but kept for compat)
LEGACY_SUMMARY_SYSTEM = (
    "You write ONE short paragraph for the user's own weekly spending "
    "summary email. Use ONLY the numbers provided. Do not give financial "
    "advice, do not invent data, do not use markdown or emoji. Plain text, "
    "2-4 sentences, second person."
)
