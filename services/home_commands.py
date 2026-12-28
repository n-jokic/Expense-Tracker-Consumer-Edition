"""services/home_commands.py — writes of the desktop Home page: the one-tap
buttons and the saved charts."""

from __future__ import annotations

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command)

_PANELS = "custom_panels"  # key inside user_settings.ui_layout


def presets_revision(presets: list[dict]) -> str:
    return canonical_request_hash({"presets": presets})


def panels_revision(settings: dict) -> str:
    return canonical_request_hash({
        "panels": (settings.get("ui_layout") or {}).get(_PANELS) or []})


def save_presets(user_id: int, presets: list[dict], *, if_match: str | None,
                 idempotency_key: str | None) -> PlanOutcome:
    import db
    from domain.money import SUPPORTED_CURRENCIES
    from services.home_queries import load_presets

    def execute(session, categories):
        check_revision(if_match, presets_revision(load_presets(user_id, session)),
                       "PRESETS")
        if len({p["id"] for p in presets}) != len(presets):
            raise rejected("Two buttons have the same id.")
        for preset in presets:
            if preset["category"] not in categories:
                raise rejected(f"Category {preset['category']!r} does not exist.")
            if (preset["subcategory"]
                    and preset["subcategory"] not in categories[preset["category"]]):
                raise rejected(f"Subcategory {preset['subcategory']!r} does not exist.")
            if preset["currency"] not in SUPPORTED_CURRENCIES:
                raise rejected(f"Currency {preset['currency']!r} is not supported.")
        db.save_settings(int(user_id), {"quick_presets": presets}, session=session)
        return True, (), "Buttons saved."

    return run_plan_command(
        user_id, "home.presets_save", {"presets": presets}, idempotency_key,
        prepare=lambda: db.effective_taxonomy(int(user_id))[1], execute=execute)


def add_panel(user_id: int, panel: dict, *,
              idempotency_key: str | None) -> PlanOutcome:
    """Save a chart from Ask. The same chart is saved only once."""
    import uuid

    import db
    from services.dashboard_panels import MAX_PANELS, _normalize
    try:
        candidate = _normalize({**panel, "period_mode": "dashboard"})
    except ValueError as exc:
        raise rejected(str(exc)) from exc

    def execute(session, _prepared):
        layout = dict(db.get_settings(int(user_id), session=session).get("ui_layout") or {})
        panels = list(layout.get(_PANELS) or [])
        for saved in panels:
            if isinstance(saved, dict) and candidate == {
                    name: value for name, value in saved.items() if name != "id"}:
                return False, (saved["id"],), "This chart is already on Home."
        if len(panels) >= MAX_PANELS:
            raise rejected(f"You can save at most {MAX_PANELS} charts. "
                           "Remove one on Home first.")
        panel_id = str(uuid.uuid4())
        layout[_PANELS] = [*panels, {**candidate, "id": panel_id}]
        db.save_settings(int(user_id), {"ui_layout": layout}, session=session)
        return True, (panel_id,), "Chart saved to Home."

    return run_plan_command(user_id, "home.panel_add", candidate,
                            idempotency_key, prepare=lambda: None, execute=execute)


def change_panel(user_id: int, panel_id: str, action: str, *,
                 if_match: str | None, idempotency_key: str | None) -> PlanOutcome:
    """Move a saved chart 'up' or 'down', or 'remove' it."""
    import db

    def execute(session, _prepared):
        settings = db.get_settings(int(user_id), session=session)
        layout = dict(settings.get("ui_layout") or {})
        panels = list(layout.get(_PANELS) or [])
        index = next((i for i, panel in enumerate(panels) if isinstance(panel, dict)
                      and panel.get("id") == panel_id), None)
        if index is None:
            raise PlanCommandError(404, "PANEL_NOT_FOUND",
                                   "This chart does not exist any more.")
        check_revision(if_match, panels_revision(settings), "PANELS")
        panel = panels.pop(index)
        if action != "remove":
            target = index - 1 if action == "up" else index + 1
            if not 0 <= target <= len(panels):
                return False, (), "The chart is already at the end."
            panels.insert(target, panel)
        layout[_PANELS] = panels
        db.save_settings(int(user_id), {"ui_layout": layout}, session=session)
        return True, (panel_id,), "Chart removed." if action == "remove" else "Chart moved."

    return run_plan_command(
        user_id, "home.panel", {"id": panel_id, "action": action},
        idempotency_key, prepare=lambda: None, execute=execute)
