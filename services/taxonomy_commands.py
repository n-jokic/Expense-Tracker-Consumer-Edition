"""services/taxonomy_commands.py — the user's category registry for the
desktop Settings page: the actions of the legacy Categories tab.

The registry is one short list, so it has one revision for all categories.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanOutcome, check_revision, rejected,
                                    run_plan_command)

MAX_CATEGORIES = 200


def _live(session, user_id: int) -> tuple[list[str], dict[str, list[str]]]:
    """Categories in display order with their subcategories."""
    from db import UserTaxonomy
    subs: dict[str, list[str]] = {}
    for row in (session.query(UserTaxonomy)
                .filter(UserTaxonomy.user_id == int(user_id),
                        UserTaxonomy.is_deleted.is_not(True))
                .order_by(UserTaxonomy.sort_order, UserTaxonomy.id)):
        names = subs.setdefault(row.category, [])
        if row.subcategory:
            names.append(row.subcategory)
    return list(subs), subs


def _revision(order: list[str], subs: dict[str, list[str]]) -> str:
    return canonical_request_hash({"categories": [[c, subs[c]] for c in order]})


def list_categories(user_id: int) -> dict:
    import db as db_module
    db_module.ensure_user_taxonomy_seeded(int(user_id))
    with db_module.get_session() as session:
        order, subs = _live(session, user_id)
        items = []
        for name in order:
            usage = db_module.can_delete_user_category(
                int(user_id), name, session=session)
            items.append({
                "name": name, "subcategories": subs[name],
                "reserved": not usage["deletable"],
                "expense_count": usage["expense_count"],
                "recurring_count": usage["recurring_count"],
                "budget_count": usage["budget_count"],
                "purchase_count": usage["purchase_count"]})
    return {"categories": items, "revision": _revision(order, subs)}


def _run(user_id: int, operation: str, payload: dict, if_match: str | None,
         key: str | None, change) -> PlanOutcome:
    """Run ``change(session, order, subs) -> message`` on the live registry."""
    import db as db_module

    def execute(session, _prepared):
        order, subs = _live(session, user_id)
        check_revision(if_match, _revision(order, subs), "CATEGORY")
        try:
            message = change(session, order, subs)
            session.flush()
        except ValueError as exc:
            raise rejected(str(exc)) from exc
        return True, (), message

    return run_plan_command(
        user_id, operation, payload, key, execute=execute,
        prepare=lambda: db_module.ensure_user_taxonomy_seeded(int(user_id)))


def _clean(names: list[str]) -> list[str]:
    return list(dict.fromkeys(n.strip() for n in names if n.strip()))


def _save(session, user_id: int, name: str, subcategories: list[str],
          order: list[str]) -> None:
    """Write one category, then number the whole list again in ``order``. The
    stored positions have gaps and no fixed step, so a single position cannot
    keep the category in its place."""
    import db as db_module
    db_module.upsert_user_category(int(user_id), name, subcategories,
                                   session=session)
    # The upsert updates rows in bulk, behind the loaded objects.
    session.flush()
    session.expire_all()
    db_module.reorder_user_categories(int(user_id), order, session=session)


def add_category(user_id: int, name: str, subcategories: list[str], *,
                 if_match: str | None, idempotency_key: str | None) -> PlanOutcome:
    name, subcategories = name.strip(), _clean(subcategories)

    def change(session, order, subs):
        if name in subs:
            raise ValueError(f"{name!r} already exists.")
        if len(order) >= MAX_CATEGORIES:
            raise ValueError(f"You can have at most {MAX_CATEGORIES} categories.")
        _save(session, user_id, name, subcategories, [*order, name])
        return f"Added {name}."

    return _run(user_id, "taxonomy.add",
                {"name": name, "subcategories": subcategories},
                if_match, idempotency_key, change)


def edit_category(user_id: int, name: str, new_name: str,
                  subcategories: list[str], *, if_match: str | None,
                  idempotency_key: str | None) -> PlanOutcome:
    """Rename a category, with all its data, and replace its subcategories."""
    import db as db_module
    new_name, subcategories = new_name.strip(), _clean(subcategories)

    def change(session, order, subs):
        if name not in subs:
            raise ValueError(f"Category {name!r} does not exist.")
        if new_name != name:
            db_module.rename_user_category(int(user_id), name, new_name,
                                           session=session)
        _save(session, user_id, new_name, subcategories,
              [new_name if c == name else c for c in order])
        return f"Saved {new_name}."

    return _run(user_id, "taxonomy.edit",
                {"name": name, "new_name": new_name,
                 "subcategories": subcategories},
                if_match, idempotency_key, change)


def reorder_categories(user_id: int, names: list[str], *, if_match: str | None,
                       idempotency_key: str | None) -> PlanOutcome:
    import db as db_module

    def change(session, order, subs):
        if sorted(names) != sorted(order):
            raise ValueError("The order must list every category once.")
        db_module.reorder_user_categories(int(user_id), names, session=session)
        return "Order saved."

    return _run(user_id, "taxonomy.reorder", {"names": names}, if_match,
                idempotency_key, change)


def delete_category(user_id: int, name: str, move_to: str | None, *,
                    if_match: str | None,
                    idempotency_key: str | None) -> PlanOutcome:
    """Delete a category. If data uses it, ``move_to`` names the category
    that receives them."""
    import db as db_module

    def change(session, order, subs):
        if name not in subs:
            raise ValueError(f"Category {name!r} does not exist.")
        usage = db_module.can_delete_user_category(int(user_id), name,
                                                   session=session)
        used = (usage["expense_count"] + usage["recurring_count"]
                + usage["budget_count"] + usage["purchase_count"])
        if not used:
            db_module.soft_delete_user_category(int(user_id), name,
                                                session=session)
            return f"Removed {name}."
        if move_to is None:
            raise ValueError(f"{used} records use {name!r}. Choose the "
                             "category that they move to.")
        if move_to not in subs:
            raise ValueError(f"Category {move_to!r} does not exist.")
        try:
            db_module.remap_user_category(int(user_id), name, move_to,
                                          session=session)
        except IntegrityError as exc:
            raise ValueError(
                f"{name!r} and {move_to!r} both have a budget for the same "
                "month. Delete one of these budgets first.") from exc
        return f"Moved everything to {move_to} and removed {name}."

    return _run(user_id, "taxonomy.delete",
                {"name": name, "move_to": move_to}, if_match, idempotency_key,
                change)
