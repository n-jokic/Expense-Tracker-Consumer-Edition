"""services/plan_layout.py — order and collapsed state of the category groups
on the Plan page. It lives in user_settings.ui_layout, in the format of the
old recurring page, so an arrangement that was made there still applies."""

from __future__ import annotations

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanOutcome, check_revision, rejected,
                                    run_plan_command)

_KEYS = ("group_order", "collapsed_groups")


def read_layout(settings: dict, area: str) -> dict:
    """``group_order``, ``collapsed_groups`` and the ``layout_revision``.
    A malformed stored value counts as empty."""
    stored = (settings.get("ui_layout") or {}).get(area)
    stored = stored if isinstance(stored, dict) else {}
    layout = {key: [name for name in stored.get(key) or [] if isinstance(name, str)]
              for key in _KEYS}
    return {**layout, "layout_revision": canonical_request_hash(layout)}


def category_rank(layout: dict, categories: list[str]):
    """Sort key of a category: the saved groups first, then the order of the
    taxonomy, then unknown categories by name."""
    order = list(dict.fromkeys([*layout["group_order"], *categories]))
    return lambda name: (order.index(name) if name in order else len(order), name)


def save_layout(user_id: int, area: str, *, group_order: list[str],
                collapsed_groups: list[str], if_match: str | None,
                idempotency_key: str | None = None) -> PlanOutcome:
    import db as db_module
    new = {"group_order": group_order, "collapsed_groups": collapsed_groups}

    def execute(session, _prepared):
        settings = db_module.get_settings(int(user_id), session=session)
        check_revision(if_match, read_layout(settings, area)["layout_revision"])
        if any(len(set(names)) != len(names) for names in new.values()):
            raise rejected("A category can be in the layout only once.")
        layout = dict(settings.get("ui_layout") or {})
        layout[area] = new
        db_module.save_settings(int(user_id), {"ui_layout": layout},
                                session=session)
        # No message: the user sees the new arrangement.
        return True, (), ""

    return run_plan_command(
        user_id, "plan.layout_save", {"area": area, **new}, idempotency_key,
        prepare=lambda: None, execute=execute)
