"""services/setup_commands.py — the first setup on the desktop: currency and
budget, then the opening position (legacy onboarding.py)."""

from __future__ import annotations

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command)


def _revision(settings: dict) -> str:
    return canonical_request_hash({key: settings.get(key) for key in (
        "default_currency", "monthly_budget", "currency_rates")})


def preferences(user_id: int) -> dict:
    """The stored values, to fill in the first setup step."""
    import db as db_module
    from domain.money import get_rates
    settings = db_module.get_settings(int(user_id))
    return {"default_currency": settings["default_currency"] or "EUR",
            "monthly_budget": settings["monthly_budget"] or 0.0,
            "rates": get_rates(settings), "revision": _revision(settings)}


def save_preferences(user_id: int, currency: str, rate: float | None,
                     monthly_budget: float, *, if_match: str | None,
                     idempotency_key: str | None = None) -> PlanOutcome:
    """Save the display currency, its rate (1 EUR = ``rate``) and the monthly
    budget. The other stored rates stay."""
    import db as db_module
    from domain.money import SUPPORTED_CURRENCIES

    def prepare():
        if currency not in SUPPORTED_CURRENCIES:
            raise rejected(f"Currency {currency!r} is not supported.")
        if currency != "EUR" and rate is None:
            raise rejected(f"Enter the exchange rate for {currency}.")

    def execute(session, _prepared):
        settings = db_module.get_settings(int(user_id), session=session)
        check_revision(if_match, _revision(settings), "SETUP")
        updates = {"default_currency": currency,
                   "monthly_budget": monthly_budget}
        if currency != "EUR":
            updates["currency_rates"] = {
                **(settings.get("currency_rates") or {}), currency: rate}
        db_module.save_settings(int(user_id), updates, session=session)
        return True, (), "Saved."

    return run_plan_command(
        user_id, "setup.preferences",
        {"currency": currency, "rate": rate, "monthly_budget": monthly_budget},
        idempotency_key, prepare=prepare, execute=execute)


def preview_opening(user_id: int, opening: dict) -> dict:
    """Check the opening position and show its effect. Writes nothing."""
    from services.commands import CommandError, preview_opening_snapshot
    from services.finance_queries import unallocated_funds_eur
    try:
        preview = preview_opening_snapshot(_snapshot(opening))
    except CommandError as exc:
        raise rejected(str(exc)) from exc
    existing = unallocated_funds_eur(int(user_id))
    cash = preview["unallocated_cash_eur"]
    return {"existing_unallocated_eur": existing,
            "unallocated_cash_eur": cash,
            "resulting_unallocated_eur": round(existing + cash, 2),
            "opening_adjustment_eur": preview["opening_adjustment_eur"],
            **preview["totals"]}


def finish(user_id: int, opening: dict, *,
           idempotency_key: str | None = None) -> PlanOutcome:
    """Add the opening position and complete the setup, once per user."""
    import db as db_module
    from services.commands import create_opening_snapshot

    def execute(session, _prepared):
        done = (session.query(db_module.User.onboarding_complete)
                .filter(db_module.User.id == int(user_id)).scalar())
        if done:
            raise PlanCommandError(409, "SETUP_ALREADY_FINISHED",
                                   "The setup is already finished.")
        result = create_opening_snapshot(int(user_id), _snapshot(opening),
                                         session=session)
        return result.changed, result.affected_ids, "Setup finished."

    return run_plan_command(user_id, "setup.finish", opening, idempotency_key,
                            prepare=lambda: None, execute=execute)


def _snapshot(opening: dict) -> dict:
    # The key that the legacy page uses: one opening position per user.
    return {**opening, "idempotency_key": "onboarding-opening-v1"}
