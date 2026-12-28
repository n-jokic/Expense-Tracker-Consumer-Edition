"""ai/changes.py — changes that the model offers on the desktop Ask page
(NJO-14).

The model never writes here. ``describe_change`` turns its tool call into a
checked offer: the values to show on the confirmation card, and the request
that the app sends after the user confirms. That request goes to the same
endpoints as the forms of the Activity, Income and Plan pages, which own the
validation, the Idempotency-Key and the revision check.
"""

from __future__ import annotations

import json
import re
from datetime import date

import services.finance_queries as fq
from ai.safety import sanitize_tool_result, sanitize_untrusted_text

# The arguments that the model sees, instead of the mutation tools of
# ai.tool_registry.TOOL_SCHEMAS. The links between a planned purchase and a
# goal are left out: no tool shows the purchases to the model.
_ENTRY = ["subcategory", "currency", "notes"]
CHANGE_SCHEMAS: dict[str, dict] = {
    "add_expense": {"required": ["description", "amount"],
                    "optional": ["category", "date", *_ENTRY]},
    "update_expense": {"required": ["ref"],
                       "optional": ["description", "amount", "category", "date", *_ENTRY]},
    "delete_expense": {"required": ["ref"], "optional": []},
    "add_income": {"required": ["amount", "income_type"],
                   "optional": ["currency", "date", "notes"]},
    "add_recurring_template": {"required": ["description", "amount", "category"],
                               "optional": ["due_day", *_ENTRY]},
    "update_recurring_template": {
        "required": ["ref"],
        "optional": ["description", "amount", "category", "due_day", *_ENTRY]},
    "delete_recurring_template": {"required": ["ref"], "optional": []},
}

CHANGE_INSTRUCTIONS = (
    " Only if the user asks to add, change or delete an entry, use add_expense, "
    "update_expense, delete_expense, add_income or a recurring_template tool. "
    "The app then asks the user to confirm. 'amount' is the number in 'currency' "
    "(default EUR); never convert it. To change or delete, first find the row "
    "with search_transactions or recurring_costs and send its 'ref'; send only "
    "the fields that change. If several rows fit, output {\"tool\": \"__answer__\"}."
)

_TITLES = {
    "add_expense": "Add an expense", "update_expense": "Change an expense",
    "delete_expense": "Delete an expense", "add_income": "Add income",
    "add_recurring_template": "Add a recurring bill",
    "update_recurring_template": "Change a recurring bill",
    "delete_recurring_template": "Remove a recurring bill",
}
_NOTES = {
    "delete_expense": "It moves to the trash of the Activity page.",
    "add_income": "If automatic deposits are on, they run for this income too.",
    "update_recurring_template": "Bills that were already logged do not change.",
    "delete_recurring_template": "Bills that were already logged stay.",
}
_TEXT_LIMITS = {"description": 200, "notes": 500}
_REDACTED = re.compile(r"\[(?:\w+_)?REDACTED\]|\[LOCAL_PATH\]")
_MAX_ROWS = 8


def planner_results(tool_calls: list, external: bool) -> tuple[str, dict[str, str]]:
    """The earlier tool results for the planner prompt. Rows that the model
    may change get a short reference, because an external provider must not
    see the ids; the second value maps each reference to its id."""
    lines, refs = [], {}
    for call in tool_calls:
        result = call.result
        for key, prefix, fields in (
                ("expenses", "E", ("date", "description", "amount", "currency", "category")),
                ("bills", "B", ("description", "amount", "currency", "category"))):
            if not isinstance(result.get(key), list):
                continue
            rows = []
            for row in result[key][:_MAX_ROWS]:
                ref = f"{prefix}{len(refs) + 1}"
                refs[ref] = str(row.get("id"))
                rows.append({"ref": ref, **{name: row.get(name) for name in fields}})
            result = {"count": len(result[key]), key: rows}
        text = json.dumps(sanitize_tool_result(result, external=external), default=str)
        lines.append(f"- {call.tool}({json.dumps(call.arguments, default=str)}) -> {text[:1600]}")
    return "\nPRIOR TOOL RESULTS:\n" + "\n".join(lines) if lines else "", refs


def _checked_values(tool: str, args: dict, taxonomy: dict) -> dict:
    from domain.validation import (validate_amount, validate_currency,
                                   validate_income_type)
    schema = CHANGE_SCHEMAS[tool]
    allowed = schema["required"] + schema["optional"]
    values = {name: value for name, value in args.items()
              if name not in ("confirm", "dry_run") and value not in (None, "")}
    unknown = sorted(set(values) - set(allowed))
    missing = [name for name in schema["required"] if name not in values]
    if unknown or missing:
        raise ValueError(f"{tool} takes {', '.join(allowed)}. "
                         f"Unknown: {unknown}. Missing: {missing}.")
    for name, value in values.items():
        if _REDACTED.search(str(value)):
            raise ValueError(f"{name} holds a redacted value. Leave it out.")
    for name, limit in _TEXT_LIMITS.items():
        if name in values:
            values[name] = sanitize_untrusted_text(values[name], max_len=limit)
            if not values[name]:
                raise ValueError(f"{name} is empty")
    if "amount" in values:
        try:
            values["amount"] = validate_amount(round(float(values["amount"]), 2))
        except (TypeError, OverflowError) as exc:
            raise ValueError("amount must be a number") from exc
    if "currency" in values:
        values["currency"] = validate_currency(str(values["currency"]))
    if "income_type" in values:
        values["income_type"] = validate_income_type(str(values["income_type"]))
        if values["income_type"] == "Hourly":
            raise ValueError("Hourly income needs hours and a rate: use the Income page.")
    if "date" in values:
        values["date"] = date.fromisoformat(str(values["date"])[:10]).isoformat()
    if "due_day" in values:
        if not re.fullmatch(r"[1-9]|[12]\d|3[01]", str(values["due_day"])):
            raise ValueError("due_day must be a whole number from 1 to 31")
        values["due_day"] = int(values["due_day"])
    if "category" in values:
        values["category"] = _pick("category", values["category"], taxonomy)
    return values


def _pick(name: str, value, options) -> str:
    for option in options:
        if option.lower() == str(value).strip().lower():
            return option
    raise ValueError(f"Unknown {name} {value!r}. Use one of: {', '.join(options)}")


def _shown(item: dict) -> dict[str, str]:
    """Label and text of each value on the confirmation card."""
    shown = {
        "Description": item.get("description"), "Type": item.get("income_type"),
        "Amount": f"{item['amount']:,.2f} {item['currency']}",
        "Date": item.get("date"), "Category": item.get("category"),
        "Subcategory": item.get("subcategory"), "Due day": item.get("due_day"),
        "Notes": item.get("notes"),
    }
    return {label: str(value) for label, value in shown.items() if value}


def describe_change(user_id: int, tool: str, args: dict, refs: dict[str, str]) -> dict:
    """The offer for one mutation tool call. A ValueError says what the model
    must correct. Nothing is written."""
    import db
    from services.bank_import_commands import suggest_category
    from services.recurring_commands import list_recurring

    if tool not in CHANGE_SCHEMAS:
        raise ValueError(f"tool not allowed: {tool}")
    taxonomy = db.effective_taxonomy(int(user_id))[1]
    values = _checked_values(tool, args, taxonomy)
    recurring = tool.endswith("recurring_template")

    current = None
    if "ref" in values:
        ref = str(values.pop("ref"))
        if ref not in refs or ref.startswith("B") != recurring:
            raise ValueError(f"Unknown ref {ref!r}. First find the row with "
                             f"{'recurring_costs' if recurring else 'search_transactions'}.")
        rows = (list_recurring(user_id) if recurring
                else fq.expense_history(user_id, expense_id=refs[ref]))["items"]
        current = next((row for row in rows if row["id"] == refs[ref]), None)
        if current is None:
            raise ValueError("This entry no longer exists.")

    if tool == "add_expense" and "category" not in values:
        guess = suggest_category(user_id, values["description"])
        values["category"] = guess["category"] or "Other"
        values.setdefault("subcategory", guess["subcategory"] or "")
    if values.get("subcategory"):
        category = values.get("category") or current["category"]
        values["subcategory"] = _pick(
            f"subcategory of {category}", values["subcategory"], taxonomy.get(category, []))
    elif "category" in values and (current is None
                                   or values["category"] != current["category"]):
        values["subcategory"] = ""

    if current is None:
        values.setdefault("currency", "EUR")
        if not recurring:
            # Fixed now, so that a confirmation after midnight saves this day.
            values.setdefault("date", date.today().isoformat())
        after, body = values, values
    elif tool.startswith("delete"):
        after, body = current, {}
    else:
        body = {name: value for name, value in values.items()
                if value != (str(current[name]) if name == "date" else current[name])}
        if not body:
            raise ValueError("The entry already has these values.")
        after = {**current, **body}
        if recurring:  # an edit of a template replaces every field
            body = {name: after[name] for name in (
                "description", "category", "subcategory", "amount", "currency",
                "due_day", "start_month", "notes", "active")}

    before = _shown(current) if tool.startswith("update") else {}
    now = _shown(after)
    return {
        "action": tool, "title": _TITLES[tool], "note": _NOTES.get(tool),
        "id": current and current["id"], "revision": current and current["revision"],
        "fields": [{"label": label, "value": now.get(label, "none"),
                    "was": before.get(label, "none")
                    if before and before.get(label) != now.get(label) else None}
                   for label in {**now, **before}],
        "body": body,
    }
