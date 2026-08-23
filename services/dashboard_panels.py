"""Validated, read-only dashboard panels saved from Ask-your-data charts."""

from __future__ import annotations

import re
import uuid
from typing import Any

from ai.charts import validate_chart_spec

MAX_PANELS = 8
_LAYOUT_KEY = "custom_panels"
_RECIPE_BY_TOOL = {
    "spending_series": "spending_trend",
    "category_breakdown": "category_spending",
    "merchant_breakdown": "top_merchants",
}
_VISUALIZATIONS = {
    "spending_trend": {"line", "bar"},
    "category_spending": {"pie", "bar"},
    "top_merchants": {"bar", "pie"},
}
_UNSAFE_TITLE = re.compile(
    r"[<>{}]|https?://|\b(?:select|insert|update|delete|drop|alter|exec|script)\b",
    re.IGNORECASE,
)


def _normalize(raw: Any, *, stored: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Panel specification must be an object.")
    allowed = {"title", "recipe", "visualization", "period_mode", "limit"}
    if stored:
        allowed.add("id")
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"Unknown panel fields: {', '.join(sorted(unknown))}.")

    title = raw.get("title")
    if not isinstance(title, str):
        raise ValueError("Panel title must be text.")
    title = " ".join(title.split())
    if not title or len(title) > 80 or _UNSAFE_TITLE.search(title):
        raise ValueError("Panel title must be 1–80 characters of safe plain text.")

    recipe = raw.get("recipe")
    visualization = raw.get("visualization")
    if recipe not in _VISUALIZATIONS:
        raise ValueError("Unknown dashboard panel recipe.")
    if visualization not in _VISUALIZATIONS[recipe]:
        raise ValueError("That visualization is not available for this recipe.")
    if raw.get("period_mode") != "dashboard":
        raise ValueError("Custom panels must follow the dashboard period.")

    try:
        limit = int(raw.get("limit", 10))
    except (TypeError, ValueError) as exc:
        raise ValueError("Panel limit must be a whole number.") from exc
    if not 3 <= limit <= 24:
        raise ValueError("Panel limit must be between 3 and 24.")

    out = {
        "title": title,
        "recipe": recipe,
        "visualization": visualization,
        "period_mode": "dashboard",
        "limit": limit,
    }
    if stored:
        try:
            out["id"] = str(uuid.UUID(str(raw.get("id"))))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("Stored panel ID is invalid.") from exc
    return out


def panel_from_tool_call(tool_call: Any) -> dict | None:
    """Convert one validated canonical chart result into a safe panel preview."""
    if not isinstance(tool_call, dict):
        return None
    recipe = _RECIPE_BY_TOOL.get(tool_call.get("tool"))
    result = tool_call.get("result")
    if not recipe or not isinstance(result, dict):
        return None
    raw_chart = result.get("_chart")
    if not isinstance(raw_chart, dict):
        return None
    rows = result.get("series") or raw_chart.get("data") or []
    chart = validate_chart_spec(raw_chart, rows)
    if chart is None or chart["type"] not in _VISUALIZATIONS[recipe]:
        return None
    limit = tool_call.get("arguments", {}).get("months", 10)
    if recipe != "spending_trend":
        limit = tool_call.get("arguments", {}).get("n", 10)
    try:
        return _normalize({
            "title": chart["title"],
            "recipe": recipe,
            "visualization": chart["type"],
            "period_mode": "dashboard",
            "limit": max(3, min(int(limit), 24)),
        })
    except (TypeError, ValueError):
        return None


def load_dashboard_panels(user_id: int) -> list[dict]:
    from db import get_settings

    layout = (get_settings(user_id) or {}).get("ui_layout") or {}
    raw_panels = layout.get(_LAYOUT_KEY, []) if isinstance(layout, dict) else []
    panels: list[dict] = []
    if isinstance(raw_panels, list):
        for raw in raw_panels[:MAX_PANELS]:
            try:
                panels.append(_normalize(raw, stored=True))
            except ValueError:
                continue
    return panels


def save_dashboard_panel(user_id: int, raw: Any) -> dict:
    """Atomically save one validated panel; exact duplicates are idempotent."""
    candidate = _normalize(raw)
    candidate["id"] = str(uuid.uuid4())
    saved: dict = candidate

    from db import atomic_update_setting_json

    def _add(layout: dict) -> dict:
        nonlocal saved
        current = []
        for item in layout.get(_LAYOUT_KEY, []) if isinstance(layout, dict) else []:
            try:
                current.append(_normalize(item, stored=True))
            except ValueError:
                continue
        fingerprint = {k: candidate[k] for k in candidate if k != "id"}
        for item in current:
            if {k: item[k] for k in item if k != "id"} == fingerprint:
                saved = item
                return layout
        if len(current) >= MAX_PANELS:
            raise ValueError(f"You can save up to {MAX_PANELS} custom panels.")
        layout[_LAYOUT_KEY] = current + [candidate]
        return layout

    atomic_update_setting_json(user_id, "ui_layout", _add)
    return saved


def delete_dashboard_panel(user_id: int, panel_id: str) -> bool:
    try:
        panel_id = str(uuid.UUID(str(panel_id)))
    except (TypeError, ValueError, AttributeError):
        return False
    removed = False

    from db import atomic_update_setting_json

    def _delete(layout: dict) -> dict:
        nonlocal removed
        panels = layout.get(_LAYOUT_KEY, []) if isinstance(layout, dict) else []
        kept = [p for p in panels if not isinstance(p, dict) or p.get("id") != panel_id]
        removed = len(kept) != len(panels)
        layout[_LAYOUT_KEY] = kept
        return layout

    atomic_update_setting_json(user_id, "ui_layout", _delete)
    return removed


def move_dashboard_panel(user_id: int, panel_id: str, direction: str) -> bool:
    """Move one owned panel by one slot; invalid IDs and boundaries are no-ops."""
    try:
        panel_id = str(uuid.UUID(str(panel_id)))
    except (TypeError, ValueError, AttributeError):
        return False
    if direction not in {"up", "down"}:
        return False

    moved = False

    from db import atomic_update_setting_json

    def _move(layout: dict) -> dict:
        nonlocal moved
        raw_panels = layout.get(_LAYOUT_KEY, []) if isinstance(layout, dict) else []
        panels: list[dict] = []
        if isinstance(raw_panels, list):
            for raw in raw_panels[:MAX_PANELS]:
                try:
                    panels.append(_normalize(raw, stored=True))
                except ValueError:
                    continue
        index = next((i for i, panel in enumerate(panels)
                      if panel["id"] == panel_id), None)
        if index is None:
            return layout
        target = index - 1 if direction == "up" else index + 1
        if not 0 <= target < len(panels):
            return layout
        panels[index], panels[target] = panels[target], panels[index]
        layout[_LAYOUT_KEY] = panels
        moved = True
        return layout

    atomic_update_setting_json(user_id, "ui_layout", _move)
    return moved
