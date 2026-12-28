"""services/rewards_commands.py — fun money, own milestones and the award of
reached milestones for the desktop (legacy app_pages/rewards.py and app.py)."""

from __future__ import annotations

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, row_revision,
                                    run_plan_command)

MAX_CUSTOM_MILESTONES = 100  # the read model returns at most this many


def award_due(user_id: int) -> list[dict]:
    """Award every newly reached milestone. Each one is won once in the
    database, so this is safe to repeat. The bonus goes to next month's fun
    money. The legacy app does this on every page run."""
    import db
    from gamification import (award_custom_milestones, award_new_milestones,
                              get_earned_milestones)
    user_id = int(user_id)
    expenses, income, savings = (db.get_expenses(user_id), db.get_income(user_id),
                                 db.get_savings(user_id))
    settings = db.get_settings(user_id)
    earned = get_earned_milestones(expenses, income, savings,
                                   db.get_budgets(user_id), settings=settings,
                                   loans_df=db.get_loans(user_id))
    badges, _bonus = award_new_milestones(user_id, earned, settings)
    own, _reward = award_custom_milestones(user_id, expenses, income, savings,
                                           settings)
    if badges or own:
        db.bump_data_revision(user_id)
    return ([{"title": m["title"], "icon": m["icon"],
              "reward_eur": float(m.get("reward") or 0)} for m in badges]
            + [{"title": m["title"], "icon": "🎯",
                "reward_eur": float(m["reward"] or 0)} for m in own])


def fun_revision(settings: dict) -> str:
    return canonical_request_hash({
        name: settings.get(name) for name in ("fun_money", "fun_categories")})


def fun_categories(settings: dict) -> list[str]:
    from utils import DEFAULT_FUN_CATEGORIES
    return [str(name) for name in
            settings.get("fun_categories") or DEFAULT_FUN_CATEGORIES if name]


def fun_money_month(settings: dict, expenses, today) -> dict:
    """Spent, allowance and milestone bonus of this calendar month."""
    from math import isfinite
    from utils import fun_spent

    def number(value) -> float:
        value = float(value or 0.0)
        return value if isfinite(value) else 0.0

    month = f"{today.year:04d}-{today.month:02d}"
    bonuses = settings.get("fun_bonuses") or {}
    if month in bonuses:
        bonus = number(bonuses[month])
    else:  # the older single-bonus fields
        bonus = (number(settings.get("fun_bonus_amount"))
                 if settings.get("fun_bonus_month") == month else 0.0)
    return {"spent_eur": round(fun_spent(expenses, fun_categories(settings),
                                         today.year, today.month), 2),
            "allowance_eur": number(settings.get("fun_money")) + bonus,
            "bonus_eur": bonus}


def save_fun_money(user_id: int, amount_eur: float, categories: list[str], *,
                   if_match: str | None,
                   idempotency_key: str | None) -> PlanOutcome:
    import db

    def execute(session, known):
        settings = db.get_settings(int(user_id), session=session)
        check_revision(if_match, fun_revision(settings), "REWARDS")
        if not categories:  # an empty list would mean the default pool
            raise rejected("Choose at least one category.")
        # A stored name stays valid after its category was removed.
        for name in categories:
            if name not in known and name not in fun_categories(settings):
                raise rejected(f"Category {name!r} does not exist.")
        db.save_settings(int(user_id), {
            "fun_money": amount_eur,
            "fun_categories": list(dict.fromkeys(categories))}, session=session)
        return True, (), "Fun money saved."

    return run_plan_command(
        user_id, "rewards.fun_money",
        {"amount_eur": amount_eur, "categories": categories}, idempotency_key,
        prepare=lambda: db.effective_taxonomy(int(user_id))[0], execute=execute)


def add_milestone(user_id: int, title: str, metric: str, target: float,
                  reward_eur: float, *,
                  idempotency_key: str | None) -> PlanOutcome:
    import db
    title = title.strip()

    def execute(session, _prepared):
        titles = [row.title for row in session.query(db.CustomMilestone.title)
                  .filter(db.CustomMilestone.user_id == int(user_id))]
        if title in titles:
            raise rejected("You already have a milestone with this name.")
        if len(titles) >= MAX_CUSTOM_MILESTONES:
            raise rejected(f"You can have at most {MAX_CUSTOM_MILESTONES} "
                           "milestones.")
        try:
            milestone_id = db.add_custom_milestone(int(user_id), {
                "title": title, "metric": metric, "target": target,
                "reward": reward_eur}, session=session)
        except ValueError as exc:
            raise rejected(str(exc)) from exc
        return True, (milestone_id,), "Milestone created."

    return run_plan_command(
        user_id, "rewards.milestone_add",
        {"title": title, "metric": metric, "target": target,
         "reward_eur": reward_eur}, idempotency_key,
        prepare=lambda: None, execute=execute)


def delete_milestone(user_id: int, milestone_id: str, *, if_match: str | None,
                     idempotency_key: str | None) -> PlanOutcome:
    """A reward that was already won stays in the fun money."""
    import db

    def execute(session, _prepared):
        row = session.get(db.CustomMilestone, milestone_id)
        if row is None or row.user_id != int(user_id):
            raise PlanCommandError(404, "MILESTONE_NOT_FOUND",
                                   "This milestone does not exist any more.")
        check_revision(if_match, row_revision(row), "REWARDS")
        db.delete_custom_milestone(int(user_id), milestone_id, session=session)
        return True, (milestone_id,), "Milestone deleted."

    return run_plan_command(
        user_id, "rewards.milestone_delete", {"id": milestone_id},
        idempotency_key, prepare=lambda: None, execute=execute)
