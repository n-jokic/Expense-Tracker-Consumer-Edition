"""
ai/router.py — deterministic fast-route + planner JSON parsing (Phase 3 A4/A5).

Deterministic aggregates bypass the LLM; local Gemma planner outputs
constrained JSON {tool, arguments} validated before execution. One repair
attempt on invalid JSON, then graceful fallback.
"""

from __future__ import annotations

import json
import re
from typing import Any
from datetime import date

MAX_TOOL_CALLS = 4
MAX_RESULT_ROWS = 100

# A chart question that does not ask for a development over time.
_CHART = r"^(?!.*(?:over time|trend))(?=.*(?:chart|plot|graph|visuali[sz]e))"

# Deterministic routing table — common questions skip the model planner entirely.
# Each pattern maps to a canonical tool; orchestrator infers args from question
# and current date without invoking the LLM.
DETERMINISTIC_PATTERNS: list[tuple[str, str]] = [
    # First, because "by category as a chart" also matches words below.
    (_CHART + r".*(?:merchant|\bshops?\b|\bstores?\b)", "merchant_breakdown"),
    (_CHART + r".*categor", "category_breakdown"),
    (r"fun money", "fun_money_status"),
    (r"improve.*financ|financial.*improve|doing financially|help.*financ", "__coach__"),
    (r"search my|find my|show my .*(?:purchases?|transactions?|expenses?)", "search_transactions"),
    (r"can i afford|afford.*(?:€|eur|euro)|purchase", "purchase_scenario"),
    (r"compare|higher.*than|more expensive|(?:spen[dt]|how much) (?:more|less)\b.*than|spending.*vs|vs.*spending", "compare_periods"),
    (r"top.*merchant|merchant.*breakdown|where.*shop", "merchant_breakdown"),
    (r"category.*breakdown|biggest expense category|top spending categor", "category_breakdown"),
    (r"search.*(?:purchase|transaction)|spend at|spent at|how much at", "search_transactions"),
    (r"how much.*spen", "aggregate_spending"),
    (r"spen.*this month|this month.*spen", "aggregate_spending"),
    (r"spending.*this month", "aggregate_spending"),
    (r"budget.*left|budget.*remaining|remaining budget", "budget_status"),
    (r"how much budget", "budget_status"),
    (r"budget runway|days.*budget|budget.*days", "budget_runway"),
    (r"subscriptions?.*(?:chang|increase|recently|went up)|changed price|price increases?|(?:that|this) period", "subscription_changes"),
    (r"recurring.*bill|recurring cost|recurring", "recurring_costs"),
    (r"income.*this month|this month.*income", "cashflow_summary"),
    (r"cashflow|cash flow", "cashflow_summary"),
    (r"months to goal|savings progress|goal progress|when will i reach", "project_savings"),
    (r"savings.*status|savings goal|how.*savings", "savings_status"),
    (r"debt|loan.*summary|how much.*owe", "debt_summary"),
    (r"anomal|unusual.*spending|unusual.*expense", "anomalies"),
    (r"forecast|next month.*spend|predict.*spending", "forecast"),
    # AI-04: chart requests route to the read-only series tool + validator
    (r"chart|plot|graph|visuali[sz]e|over time|trend", "__series__"),
]

# Lightweight period/category extraction for deterministic tool args.
_CATEGORY_HINTS = [
    "groceries", "dining out", "transport", "entertainment", "utilities",
    "healthcare", "shopping", "travel", "housing", "education", "other",
    "food & dining", "grocery",
]

# "May I set…" asks for permission and does not name a month (NJO-34).
_MAY_VERB = r"\bmay (?=(?:i|we)\b)"

_MONTHS = {
    name: index for index, name in enumerate(
        ("january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"), start=1
    )
}

def _category_name(hint: str) -> str:
    # Return canonical capitalised form
    return {
        "healthcare": "Health",
        "utilities": "Housing & Utilities",
        "housing": "Housing & Utilities",
        "food & dining": "Food & Dining",
        "grocery": "Groceries",
    }.get(hint, hint.title())


def _extract_category(question: str) -> str | None:
    q = question.lower()
    return next((_category_name(hint) for hint in _CATEGORY_HINTS if hint in q), None)


# These tools report what already happened.
_HISTORY_TOOLS = frozenset({
    "aggregate_spending", "category_breakdown", "merchant_breakdown",
    "cashflow_summary",
})

# Periods that the month-based tools cannot answer. Without this check they
# would answer with the whole current month.
_OTHER_PERIOD = r"\b(?:yesterday|today|tonight|weeks?|weekend|quarters?|years?|days|months|since)\b"


def _extract_month(question: str, today: date, tool: str = "") -> tuple[int, int]:
    """Return the month named by the question, defaulting to the current month.

    For a history tool, a month without a year is its latest occurrence:
    "in December" asked in January is the December of last year. A purchase
    looks forward, to the next occurrence."""
    q = re.sub(_MAY_VERB, "", question.lower())
    explicit = re.search(r"\b(" + "|".join(_MONTHS) + r")\s+(20\d{2})\b", q)
    if explicit:
        return int(explicit.group(2)), _MONTHS[explicit.group(1)]
    for name, month in _MONTHS.items():
        if re.search(rf"\b{name}\b", q):
            if tool in _HISTORY_TOOLS and month > today.month:
                return today.year - 1, month
            if tool == "purchase_scenario" and month < today.month:
                return today.year + 1, month
            return today.year, month
    if "last month" in q or "previous month" in q:
        return (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return today.year, today.month


# "Delete my Lidl purchase" asks for a change, so no report can answer it.
# The phone has the same expression (mobile/core/src/ask.ts).
_CHANGE_REQUEST = re.compile(
    r"\W*(?:(?:please|can you|could you|i want to|i would like to|i'd like to)\s+)*"
    r"(?:add(?! up)|log|record|book|enter|delete|remove|cancel|edit|update(?! me)"
    r"|rename|correct|change(?! in))\b")

# A period that a comparison can name. The phone has the same expression.
_YEAR = r"(?:(?: of|,)? (?P<%s>20\d\d|this year|last year))?"
_COMPARED = re.compile(
    r"\b(?:(?P<month>" + "|".join(_MONTHS) + ")" + _YEAR % "month_year"
    + r"|q(?P<quarter>[1-4])" + _YEAR % "quarter_year"
    + r"|(?P<year>20\d\d)"
    r"|same (?:month|quarter|period|time) (?P<same>last year)"
    r"|(?P<which>this|last|previous) (?P<unit>month|quarter|year)"
    r"|(?P<season_which>this|last) (?P<season>spring|summer|autumn|fall|winter)"
    r"|(?P<days_which>last|previous|past) (?P<days>[1-9]\d{0,2}) days)\b")

# The other words of a comparison that needs only two periods and a category.
_COMPARE_WORDS = frozenset(
    "a all and are between by compare compared comparing comparison did do does down "
    "expense expenses expensive for has have higher how i in is it less lower me more much my "
    "of on or overall please show s spend spending spent than the to total up versus vs "
    "was were what with".split())


def _compared_periods(question: str, today: date) -> tuple[tuple[date, date], ...] | None:
    """The two periods (start, exclusive end) that a comparison names.

    One period such as "last month" is compared with the one next to it.
    None when the question needs more than these periods and a category: a
    comparison of other periods would be a wrong answer."""
    q = re.sub(_MAY_VERB, "", question.lower())
    named = list(_COMPARED.finditer(q))
    category, rest = _extract_category(q), _COMPARED.sub(" ", q)
    for hint in _CATEGORY_HINTS:
        if _category_name(hint) == category:
            rest = rest.replace(hint, " ")
    if set(re.findall(r"\w+", rest)) - _COMPARE_WORDS:
        return None

    years = [match["month_year"] or match["quarter_year"] for match in named
             if match["month"] or match["quarter"]]
    fixed_years = {int(year) for year in years if year and year.isdigit()}
    if None in years and ({"this year", "last year"} & set(years)):
        return None  # "May vs June last year": the year of May is open
    seasons = {(match["season_which"], match["season"]) for match in named if match["season"]}
    if any(which == "last" and ("this", season) not in seasons for which, season in seasons):
        return None  # "last summer" alone can be the one of this year
    now = today.year * 12 + today.month - 1
    # (unit, length, position): months count from year 0, days are ordinals.
    periods: list[tuple[str, int, int]] = []
    for match in named:
        before = periods[-1] if periods else None
        if match["month"] or match["quarter"]:
            unit, length = "months", 1 if match["month"] else 3
            offset = _MONTHS[match["month"]] - 1 if match["month"] else int(match["quarter"]) * 3 - 3
            year = match["month_year"] or match["quarter_year"]
            if year is None and len(fixed_years) == 1:
                position = min(fixed_years) * 12 + offset
            elif year is None:  # its latest occurrence
                position = today.year * 12 + offset
                position -= 12 if position > now else 0
            elif year.isdigit():
                position = int(year) * 12 + offset
            else:
                position = (today.year - (year == "last year")) * 12 + offset
        elif match["year"]:
            unit, length, position = "months", 12, int(match["year"]) * 12
        elif match["same"]:
            if before is None:
                return None
            unit, length, position = before
            position -= 12 if unit == "months" else 365
        elif match["season"]:  # winter starts in December
            unit, length = "months", 3
            position = today.year * 12 + {"spring": 2, "summer": 5, "winter": 11}.get(match["season"], 8)
            position -= (12 if position > now else 0) + (12 if match["season_which"] == "last" else 0)
        elif match["days"]:
            unit, length = "days", int(match["days"])
            position = today.toordinal() + 1 - length
        else:
            unit, length = "months", {"month": 1, "quarter": 3, "year": 12}[match["unit"]]
            position = now // length * length - (0 if match["which"] == "this" else length)
        if "previous" in (match["which"], match["days_which"]) and before:
            position = before[2] - length
        periods.append((unit, length, position))

    if len(periods) == 1 and (named[0]["which"] or named[0]["days"]):
        unit, length, position = periods[0]
        if named[0]["which"] in ("last", "previous"):
            position += length
        periods = [(unit, length, position), (unit, length, position - length)]
    if len(periods) != 2 or periods[0][:2] != periods[1][:2] or periods[0] == periods[1]:
        return None

    def day(unit: str, position: int) -> date:
        return (date.fromordinal(position) if unit == "days"
                else date(position // 12, position % 12 + 1, 1))

    return tuple((day(unit, position), day(unit, position + length))
                 for unit, length, position in periods)


def fast_route(question: str) -> str | None:
    """Return a tool name for deterministic fast-path, or None to use planner."""
    q = question.lower()
    if _CHANGE_REQUEST.match(q):
        return None
    for pat, tool in DETERMINISTIC_PATTERNS:
        if re.search(pat, q):
            if tool in _HISTORY_TOOLS and (
                    re.search(_OTHER_PERIOD, q)
                    or (re.search(r"\b20\d{2}\b", q)
                        and not re.search(rf"\b(?:{'|'.join(_MONTHS)})\b", q))):
                return None
            if tool == "compare_periods" and _compared_periods(question, date.today()) is None:
                return None
            return tool
    return None


# Tools whose arguments include a {year, month} period pair.
_YEAR_MONTH_TOOLS = frozenset({
    "aggregate_spending", "category_breakdown", "merchant_breakdown",
    "cashflow_summary", "budget_status", "purchase_scenario",
})

_INT_FIELDS = ("year", "month", "n", "limit", "term_months")


def repair_missing_dates(tool: str, arguments: dict | None, question: str,
                         today: date | None = None) -> tuple[dict, bool]:
    """AI-02: deterministic argument repair BEFORE any model repair round.

    Fills missing ``year``/``month`` from the original question (explicit
    month, month name, or "last month" all resolve correctly via
    ``_extract_month``; no month named means the current month) and coerces
    numeric-string arguments to numbers so type validation passes without a
    second model call.

    Returns ``(arguments, ambiguous)`` — ``ambiguous`` is True when the
    question names two or more DIFFERENT months and the caller should ask
    for clarification instead of guessing.
    """
    today = today or date.today()
    args = dict(arguments or {})

    # Numeric coercion first: models often emit "2025" instead of 2025.
    for k in _INT_FIELDS:
        v = args.get(k)
        if isinstance(v, str):
            try:
                args[k] = int(v.strip())
            except (ValueError, TypeError):
                match = re.match(r"^\s*(\d+)", v)
                if match:
                    args[k] = int(match.group(1))
    for k in ("total_budget_eur", "principal_eur", "annual_rate_pct",
              "extra_monthly_eur", "purchase_eur", "multiplier"):
        v = args.get(k)
        if isinstance(v, str):
            try:
                args[k] = float(v.replace(",", "").strip())
            except (ValueError, TypeError):
                pass

    # Period ambiguity check on the raw question (distinct month names).
    q = re.sub(_MAY_VERB, "", question.lower())
    months_named = {_MONTHS[m] for m in _MONTHS if re.search(rf"\b{m}\b", q)}
    ambiguous = len(months_named) > 1

    if tool in _YEAR_MONTH_TOOLS:
        year, month = _extract_month(question, today, tool)
        if "year" not in args:
            args["year"] = year
        if "month" not in args:
            args["month"] = month
    return args, ambiguous


def _extract_json_object(text: str) -> dict | None:
    """Extract first JSON object substring and parse it."""
    # Try direct parse first
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Try to find JSON object with balanced braces (simple heuristic)
    # Look for outermost { ... } that parses
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:i+1]
                    try:
                        obj = json.loads(candidate)
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        pass
                    break
        start = text.find("{", start + 1)
    return None


def parse_local_tool_json(text: str) -> dict | None:
    """Parse constrained {tool, arguments} JSON from local model output.

    Validates that 'tool' is a known finance tool. Returns {"tool": ..., "arguments": ...}
    or None if invalid. Does NOT validate argument values — that is done by
    validate_tool_call.
    """
    if not text or not text.strip():
        return None
    # Lazy import to avoid circular
    try:
        from ai.tool_registry import TOOLS
    except Exception:
        TOOLS = {}
    obj = _extract_json_object(text)
    if obj is None:
        return None
    if not isinstance(obj, dict):
        return None
    tool = obj.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        return None
    args = obj.get("arguments", {})
    if not isinstance(args, dict):
        # Allow flat object where keys besides 'tool' are args
        args = {k: v for k, v in obj.items() if k != "tool"}
        if not isinstance(args, dict):
            return None
    # Ensure arguments is a dict
    if "arguments" in obj and isinstance(obj["arguments"], dict):
        args = obj["arguments"]
    return {"tool": tool, "arguments": args}


def validate_tool_call(tool: str, arguments: dict) -> tuple[bool, str | None]:
    """Validate tool name and argument types against TOOL_SCHEMAS if available.

    Returns (ok, error_message). This is structural validation only — value
    validation (e.g. unknown category) is handled by the domain layer and
    returned as a tool error, not a routing error.
    """
    try:
        from ai.tool_registry import TOOLS, TOOL_SCHEMAS
    except Exception:
        return True, None
    if tool not in TOOLS:
        return False, f"unknown tool: {tool}"
    schema = TOOL_SCHEMAS.get(tool) if "TOOL_SCHEMAS" in dir(__import__("ai.tool_registry", fromlist=["TOOL_SCHEMAS"])) else None
    # If no schema, accept any dict args
    try:
        from ai.tool_registry import TOOL_SCHEMAS as _schemas
        schema = _schemas.get(tool)
    except Exception:
        schema = None
    if schema is None:
        return True, None
    required = schema.get("required", [])
    for req in required:
        if req not in arguments:
            return False, f"missing required argument: {req}"
    # Type checks for known fields (lightweight)
    for k, v in arguments.items():
        if k in ("year", "month", "n", "limit", "term_months"):
            if not isinstance(v, int):
                try:
                    int(v)
                except Exception:
                    return False, f"argument {k} must be int"
        if k in ("total_budget_eur", "principal_eur", "annual_rate_pct", "extra_monthly_eur", "purchase_eur", "multiplier"):
            try:
                float(v)
            except Exception:
                return False, f"argument {k} must be numeric"
    return True, None


def infer_deterministic_args(tool: str, question: str, today: date | None = None) -> dict:
    """Infer minimal args for a deterministic tool call from question + date."""
    today = today or date.today()
    cat = _extract_category(question)
    if tool == "aggregate_spending":
        year, month = _extract_month(question, today, tool)
        args: dict[str, Any] = {"year": year, "month": month}
        if cat:
            args["category"] = cat
        return args
    if tool == "budget_status":
        return {"year": today.year, "month": today.month}
    if tool == "budget_runway":
        return {"period_start": today.replace(day=1).isoformat()}
    if tool == "category_breakdown":
        year, month = _extract_month(question, today, tool)
        return {"year": year, "month": month}
    if tool == "merchant_breakdown":
        year, month = _extract_month(question, today, tool)
        return {"year": year, "month": month, "n": 5}
    if tool == "cashflow_summary":
        year, month = _extract_month(question, today, tool)
        return {"year": year, "month": month}
    if tool == "search_transactions":
        match = re.search(r"\b(?:at|for)\s+(?:the\s+)?['\"]?([\w .&-]+?)(?:['\"]?\s+(?:this|last|in)\b|[?!.]?$)", question, re.I) \
            or re.search(r"\bmy\s+([\w .&-]+?)\s+(?:purchase|transaction|expense)s?\b", question, re.I)
        return {"query": (match.group(1) if match else question).strip(), "limit": 20}
    if tool == "purchase_scenario":
        amount = re.search(r"(?:€|eur\s*|euro\s*)([\d.,]+)|([\d.,]+)\s*(?:€|eur|euro)", question, re.I)
        if amount is None:
            return {"purchase_eur": 0, "year": today.year, "month": today.month}
        value = (amount.group(1) or amount.group(2)).replace(",", "")
        year, month = _extract_month(question, today, tool)
        return {"purchase_eur": float(value), "year": year, "month": month}
    if tool in ("recurring_costs", "savings_status", "debt_summary", "fun_money_status", "forecast", "anomalies", "subscription_changes"):
        return {}
    if tool == "project_savings":
        return {"goal_name": ""}
    if tool == "compare_periods":
        periods = _compared_periods(question, today)
        if periods is None:
            return {}
        (start_a, end_a), (start_b, end_b) = periods
        args = {"start_a": start_a.isoformat(), "end_a": end_a.isoformat(),
                "start_b": start_b.isoformat(), "end_b": end_b.isoformat()}
        if cat:
            args["category"] = cat
        return args
    return {}
