"""services/planned_purchases.py — planned purchases for the desktop Plan
page: the actions of the legacy page (app_pages/big_purchases.py). The rules
for buying, refunding and funding stay in services/purchase_commands.py."""

from __future__ import annotations

from datetime import date
from statistics import median

import finance as fin
from domain.money import MAX_SAVINGS_TARGET, find_rate, to_eur
from services import purchase_commands
from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_category, check_revision,
                                    converted_eur, rejected, row_revision,
                                    run_plan_command, user_rates)
from services.plan_layout import category_rank, read_layout

_FUNDING_FIELDS = ("funding_source", "funding_goal_ref", "new_goal_name",
                   "new_goal_target_eur")


def _items(session, user_id: int) -> list:
    from db import BigPurchase
    return (session.query(BigPurchase)
            .filter(BigPurchase.user_id == int(user_id))
            .order_by(BigPurchase.created_at.asc(), BigPurchase.name.asc())
            .all())


def _checked_item(session, user_id: int, purchase_id: str, if_match: str | None):
    for row in _items(session, user_id):
        if row.id == purchase_id:
            check_revision(if_match, row_revision(row))
            return row
    raise PlanCommandError(404, "PURCHASE_NOT_FOUND",
                           "Planned purchase not found.")


def _order_revision(items: list) -> str:
    return canonical_request_hash({"order": sorted(
        (row.id, row.category or "", row.sort_order or 0)
        for row in items if row.status != "bought")})


def list_purchases(user_id: int) -> dict:
    """Open items in the order of the legacy page, then the bought ones. The
    arrangement of the category groups is saved, which legacy did not do."""
    import db as db_module
    settings = db_module.get_settings(int(user_id))
    rates = user_rates(user_id)
    layout = read_layout(settings, "big_purchases")
    rank = category_rank(layout, db_module.effective_taxonomy(int(user_id))[0])
    savings = db_module.get_savings(int(user_id)).to_dict("records")
    salary_currency = settings.get("salary_currency") or "EUR"
    salary_eur = (to_eur(float(settings.get("salary_amount") or 0.0),
                         salary_currency, rates)
                  if find_rate(salary_currency, rates) else 0.0)
    hourly_rate, rate_source = fin.derive_hourly_rate(
        db_module.get_income(int(user_id)), salary_eur)
    with db_module.get_session() as session:
        rows = _items(session, user_id)
        goals = {name: purchase_commands.goal_anchor_ref(session, int(user_id), name)
                 for name in sorted({str(r["goal_name"]) for r in savings
                                     if r["goal_name"]})}
        items = []
        for row in rows:
            source, ref = row.funding_source, row.funding_goal_ref
            if source == purchase_commands.FUNDING_SAVINGS_GOAL:
                # The stored row can be another deposit of the same goal.
                name = purchase_commands.resolve_funding_goal_name_in_session(
                    session, int(user_id), ref)
                ref = goals.get(name, ref)
            price_eur = float(row.price_eur or 0.0)
            currency = row.currency or "EUR"
            pending = row.status != "bought"
            items.append({
                "id": row.id, "name": row.name or "",
                "category": row.category or "",
                "price": float(row.price or 0.0),
                "currency": currency,
                "price_eur": round(price_eur, 2),
                # What a purchase costs now: buying uses the current rates.
                # None without a rate: the item cannot be bought then.
                "buy_price_eur": round(to_eur(
                    float(row.price or 0.0), currency, rates), 2)
                if find_rate(currency, rates) else None,
                "usage_hours": float(row.usage_hours or 0.0),
                "importance": int(row.importance or 3),
                "status": row.status or "wishlist", "notes": row.notes or "",
                "funding_source": source, "funding_goal_ref": ref,
                "funding_summary": purchase_commands.funding_summary(
                    {"funding_source": source, "funding_goal_ref": ref},
                    savings) if pending else "",
                "work_hours": round(price_eur / hourly_rate, 1)
                if pending and hourly_rate > 0 else None,
                "quadrant": None, "sort_order": row.sort_order or 0,
                "revision": row_revision(row)})
        order_revision = _order_revision(rows)
    placed = [item for item in items if item["work_hours"] is not None]
    # Legacy limits for a list that is too short for a median.
    limits = (20.0, 10.0)
    if len(placed) >= 2:
        limits = (median(item["work_hours"] for item in placed),
                  median(item["usage_hours"] for item in placed))
    for item in placed:
        item["quadrant"] = fin.classify_quadrant(
            item["work_hours"], item["usage_hours"], *limits)
    # The rows come in creation order and the sort is stable.
    items.sort(key=lambda item: (
        item["status"] == "bought",
        rank(item["category"]), item.pop("sort_order")))
    return {"items": items,
            "goals": [{"ref": ref, "name": name} for name, ref in goals.items()],
            "hourly_rate_eur": round(hourly_rate, 2),
            "hourly_rate_source": rate_source,
            "median_work_hours": limits[0], "median_usage_hours": limits[1],
            "order_revision": order_revision,
            "collapsed_groups": layout["collapsed_groups"],
            "layout_revision": layout["layout_revision"]}


def _set_funding(session, user_id: int, row, funding: dict) -> None:
    source, ref = funding["funding_source"], funding["funding_goal_ref"]
    if source == "new_goal":
        source = purchase_commands.FUNDING_SAVINGS_GOAL
        ref = purchase_commands.create_wishlist_target(
            int(user_id), funding["new_goal_name"],
            target_eur=funding["new_goal_target_eur"],
            session=session).affected_ids[0]
    elif source == purchase_commands.FUNDING_SAVINGS_GOAL:
        stored = row.funding_goal_ref
        goal = purchase_commands.resolve_funding_goal_name_in_session(
            session, int(user_id), stored)
        # Unchanged: also for a goal that is gone, or another row of the goal.
        if row.funding_source == source and (ref == stored or (
                goal and goal == purchase_commands
                .resolve_funding_goal_name_in_session(session, int(user_id), ref))):
            return
    elif source == row.funding_source:
        return
    purchase_commands.set_purchase_funding(
        int(user_id), row.id, source=source, goal_ref=ref, session=session)


def save_purchase(user_id: int, fields: dict, *, purchase_id: str | None = None,
                  if_match: str | None = None,
                  idempotency_key: str | None = None) -> PlanOutcome:
    """Create an item, or replace the fields of ``purchase_id``. The expense
    of a bought item stays unchanged. A new savings goal is written in the
    same transaction."""
    import db as db_module

    def prepare():
        return db_module.effective_taxonomy(int(user_id))[1], user_rates(user_id)

    def execute(session, prepared):
        taxonomy, rates = prepared
        values = {name: value for name, value in fields.items()
                  if name not in _FUNDING_FIELDS}
        values["name"] = values["name"].strip()
        if not values["name"]:
            raise rejected("Please give the item a name.")
        row = None
        if purchase_id is not None:
            row = _checked_item(session, user_id, purchase_id, if_match)
        if (values["status"] == "bought") != (
                row is not None and row.status == "bought"):
            raise rejected("Only buying or refunding an item changes whether "
                           "it is bought.")
        check_category(taxonomy, values["category"],
                       current=row and (row.category, ""))
        if row is None or (row.price, row.currency) != (
                values["price"], values["currency"]):
            values["price_eur"] = converted_eur(
                values["price"], values["currency"], rates, MAX_SAVINGS_TARGET)
        if row is None:
            for other in _items(session, user_id):
                if (other.name, other.category) == (
                        values["name"], values["category"]):
                    return False, (other.id,), (
                        "An item with this name and category already exists.")
            row = db_module.BigPurchase(user_id=int(user_id), **values)
            session.add(row)
            action, message = "CREATE", "Added to your planned purchases."
        else:
            for name, value in values.items():
                setattr(row, name, value)
            action, message = "UPDATE", "Planned purchase updated."
        session.flush()
        db_module.log_audit(session, int(user_id), action, "big_purchases",
                            row.id, values)
        _set_funding(session, user_id, row, fields)
        return True, (row.id,), message

    return run_plan_command(
        user_id, "plan.purchase_save", {"id": purchase_id, **fields},
        idempotency_key, prepare=prepare, execute=execute)


def delete_purchase(user_id: int, purchase_id: str, *, if_match: str | None,
                    idempotency_key: str | None = None) -> PlanOutcome:
    """Delete an item for good, as in the legacy app. The expense and the
    savings withdrawal of a bought item remain."""
    import db as db_module

    def execute(session, _prepared):
        row = _checked_item(session, user_id, purchase_id, if_match)
        session.delete(row)
        db_module.log_audit(session, int(user_id), "DELETE", "big_purchases",
                            purchase_id, {})
        return True, (purchase_id,), "Planned purchase deleted."

    return run_plan_command(user_id, "plan.purchase_delete", {"id": purchase_id},
                            idempotency_key, prepare=lambda: None,
                            execute=execute)


def buy_purchase(user_id: int, purchase_id: str, *, if_match: str | None,
                 idempotency_key: str | None = None) -> PlanOutcome:
    """Log the item as an expense of today, paid from its funding source."""
    def execute(session, rates):
        row = _checked_item(session, user_id, purchase_id, if_match)
        if row.status == "bought":
            raise rejected("This item was already bought.")
        result = purchase_commands.buy_wishlist_item(
            int(user_id), row.id, entry_date=date.today(),
            amount_eur=converted_eur(float(row.price or 0.0),
                                     row.currency or "EUR", rates,
                                     MAX_SAVINGS_TARGET),
            session=session)
        return True, result.affected_ids, f"{row.name} is logged as an expense."

    return run_plan_command(
        user_id, "plan.purchase_buy", {"id": purchase_id}, idempotency_key,
        prepare=lambda: user_rates(user_id), execute=execute)


def refund_purchase(user_id: int, purchase_id: str, *, if_match: str | None,
                    idempotency_key: str | None = None) -> PlanOutcome:
    """Reverse a purchase: the expense and the savings withdrawal go, and the
    item gets its earlier status back."""
    def execute(session, _prepared):
        row = _checked_item(session, user_id, purchase_id, if_match)
        result = purchase_commands.refund_wishlist_item(
            int(user_id), row.id, session=session)
        return True, result.affected_ids, (
            f"{row.name} is back in your list. Its expense was removed.")

    return run_plan_command(
        user_id, "plan.purchase_refund", {"id": purchase_id}, idempotency_key,
        prepare=lambda: None, execute=execute)


def reorder_purchases(user_id: int, *, category: str, ids: list[str],
                      if_match: str | None,
                      idempotency_key: str | None = None) -> PlanOutcome:
    """Save the order of the open items of one category. An item of another
    category in ``ids`` moves to this one."""
    import db as db_module

    def execute(session, taxonomy):
        items = _items(session, user_id)
        check_revision(if_match, _order_revision(items))
        rows = {row.id: row for row in items if row.status != "bought"}
        own = {row.id for row in rows.values() if row.category == category}
        if len(set(ids)) != len(ids) or not own <= set(ids) <= set(rows):
            raise rejected("The order must list every open item of the "
                           "category once.")
        if not set(ids) <= own:
            check_category(taxonomy, category)
        for position, purchase_id in enumerate(ids):
            row = rows[purchase_id]
            changes = {}
            if row.sort_order != position:
                changes["sort_order"] = position
            if row.category != category:
                changes["category"] = category
            for name, value in changes.items():
                setattr(row, name, value)
            if changes:
                db_module.log_audit(session, int(user_id), "UPDATE",
                                    "big_purchases", purchase_id, changes)
        return True, tuple(ids), "Order saved."

    return run_plan_command(
        user_id, "plan.purchase_reorder", {"category": category, "ids": ids},
        idempotency_key, prepare=lambda: db_module.effective_taxonomy(int(user_id))[1], execute=execute)
