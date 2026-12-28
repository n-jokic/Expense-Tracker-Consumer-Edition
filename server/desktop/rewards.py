"""Rewards page for the native desktop client (Wave 5G-G5, writes NJO-14).

Mirrors the legacy page (app_pages/rewards.py) READ surface: the fun-money
band (this-month fun spend vs allowance incl. the active milestone bonus),
the logging streak (current + the page's best-streak metric), the badge wall
(catalog order, earned dates from the persisted UserMilestone rows, locked
progress hints), the recent unlocks feed, the next-milestone hint, and the
user's custom milestones. The writes at the end go through
services/rewards_commands.py.

Data source (documented choice): the legacy page builds its frames through
queries.py (q.expenses/q.income/q.savings/q.budgets/q.loans), whose
st.cache_data(ttl=300) wrappers are inert-but-hazardous outside a Streamlit
runtime (the version key freezes at 0, so the desktop server would serve
up-to-5-minute-stale windows right after a mutation — the documented
precedent in server/desktop/audit_log.py). This module therefore reads the
same storage truth DIRECTLY, like every desktop read module:
db.get_expenses/get_income/get_savings/get_budgets/get_loans/get_settings/
get_custom_milestones (dashboard_data.py:67 and wealth.py precedent). The
persisted unlock dates come from the UserMilestone rows via the same inline
session read app_pages/rewards.py:46-48 performs — db's
get_earned_milestone_ids drops earned_at, which this page renders.

All money values are EUR as stored (expenses sum amount_eur; fun_money and
the fun bonuses are stored in EUR after the legacy forms' to_eur on save) —
the same EUR-by-storage convention as /home and /wealth; display-currency
formatting stays client-side. Timestamps serialize ISO like the siblings.
No secrets: fun_money/fun_categories/fun_bonuses are non-secret settings
(the safe bootstrap keys family), and nothing else from the settings row is
projected.
"""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime
import math
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

import db
from db import utc_ts
from gamification import (CUSTOM_METRIC_LABELS, MILESTONES, MILESTONE_INDEX,
                          _next_milestone_hint, custom_metric_value,
                          get_earned_milestones, get_logging_streak)
from services import rewards_commands
from services.plan_commands import row_revision
from utils import fun_spent, progress_ratio
from .activity_mutations import MutationResponse
from .contracts import ErrorResponse
from .plan_actions import (_CREATE_ERRORS, _IF_MATCH, _KEY, _WRITE_ERRORS,
                           _response)

_ERROR_RESPONSES = {status: {"model": ErrorResponse}
                    for status in (401, 404, 405, 422, 500)}

# The legacy page renders the most recent 6 unlocks ("Recent unlocks").
_RECENT_UNLOCK_CAP = 6


class QueuedBonus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str
    amount_eur: float


class FunMoneyBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spent_eur: float
    # fun_money + the bonus active for THIS month (per-month fun_bonuses map,
    # legacy fun_bonus_month/fun_bonus_amount fallback) — the legacy KPI band.
    allowance_eur: float
    bonus_eur: float
    # utils.progress_ratio(spent, allowance): clamped to [0, 1], 0.0 when the
    # allowance is missing or not positive (the legacy "set your allowance"
    # caption case).
    progress_ratio: float
    # The edit form: the stored allowance without a bonus, the pool, and the
    # names to choose from (a removed category that is still in the pool too).
    base_eur: float
    categories: list[str]
    category_options: list[str]
    queued_bonuses: list[QueuedBonus]  # bonuses of later months
    revision: str


class EarnedMilestoneRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    # UserMilestone.earned_at — None until the award flow persisted the badge
    # (the legacy wall renders "?" for that window). pandas Timestamps from
    # the ORM rows validate as datetimes and serialize ISO like siblings.
    earned_at: datetime | None = None


class MilestonesBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalog_total: int = Field(ge=0)
    earned_count: int = Field(ge=0)
    earned: list[EarnedMilestoneRef] = Field(max_length=100)
    # _next_milestone_hint's closest-unearned string, verbatim; None when the
    # pinned catalog hints run out.
    next_hint: str | None = Field(default=None, max_length=300)


class BadgeCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=120)
    icon: str = Field(max_length=16)
    desc: str = Field(max_length=200)
    reward_eur: float
    earned: bool
    earned_at: datetime | None = None
    # Locked badges carry the legacy progress hint ("3/50", "45%"); earned
    # badges never do (the wall shows the earned date instead).
    progress_hint: str | None = Field(default=None, max_length=40)


class UnlockItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=120)
    icon: str = Field(max_length=16)
    earned_at: datetime | None = None


class CustomMilestoneItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=200)
    metric: str = Field(max_length=64)
    # CUSTOM_METRIC_LABELS label (raw metric fallback — legacy parity).
    metric_label: str = Field(max_length=120)
    target: float
    reward_eur: float
    # custom_metric_value for the row's metric over the user's frames.
    value: float
    # min(max(value/target, 0), 1) — the legacy row progress (0.0 when the
    # target is not positive).
    progress: float
    achieved: bool
    achieved_at: datetime | None = None
    revision: str


class MetricOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str


class FunMoneyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount_eur: float = Field(ge=0, le=1_000_000)
    categories: list[str] = Field(max_length=500)


class MilestoneInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    title: str = Field(min_length=1, max_length=200)
    metric: str = Field(max_length=64)
    target: float = Field(gt=0, le=1_000_000_000)
    reward_eur: float = Field(ge=0, le=1_000_000)


class Award(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    icon: str
    reward_eur: float


class AwardsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    awarded: list[Award]


class RewardsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: Date
    fun_money: FunMoneyBlock
    # get_logging_streak over the user's expenses.
    streak: int = Field(ge=0)
    # The legacy page's "Best streak" metric, computed from the same frame.
    best_streak: int = Field(ge=0)
    milestones: MilestonesBlock
    badges: list[BadgeCard] = Field(max_length=100)
    recent_unlocks: list[UnlockItem] = Field(max_length=_RECENT_UNLOCK_CAP)
    custom_milestones: list[CustomMilestoneItem] = Field(max_length=100)
    metrics: list[MetricOption]


def _number(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _as_datetime(value: Any) -> Any:
    """NaT/None-safe passthrough so empty dates serialize as null."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return value


def register_rewards_routes(api, current_user: Callable[..., dict[str, Any]],
                            require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.get("/rewards", response_model=RewardsResponse,
                responses=_ERROR_RESPONSES, tags=["rewards"])
    def rewards(user: dict[str, Any] = Depends(current_user)) -> RewardsResponse:
        uid = int(user["user_id"])
        today = Date.today()

        # The legacy page's four frames + settings + loans, read fresh from
        # storage (see module docstring for the non-cached choice).
        dfe = db.get_expenses(uid)
        dfi = db.get_income(uid)
        dfs = db.get_savings(uid)
        dfb = db.get_budgets(uid)
        settings = db.get_settings(uid) or {}

        earned = get_earned_milestones(dfe, dfi, dfs, dfb, settings=settings,
                                       loans_df=db.get_loans(uid))
        earned_ids = {m["id"] for m in earned}
        with db.get_session() as session:
            rows = (session.query(db.UserMilestone)
                    .filter(db.UserMilestone.user_id == uid).all())
            milestone_revisions = {
                row.id: row_revision(row) for row in session.query(db.CustomMilestone)
                .filter(db.CustomMilestone.user_id == uid)}
        earned_dates = {r.milestone_id: r.earned_at for r in rows}

        # ── Fun money (legacy math verbatim, app_pages/rewards.py:56-71) ────
        fun_allowance = _number(settings.get("fun_money"))
        fun_cats = rewards_commands.fun_categories(settings)
        fun_month = fun_spent(dfe, fun_cats, today.year, today.month)
        month_key = f"{today.year:04d}-{today.month:02d}"
        bonuses_map = settings.get("fun_bonuses") or {}
        if month_key in bonuses_map:
            bonus = _number(bonuses_map[month_key])
        elif settings.get("fun_bonus_month") == month_key:
            bonus = _number(settings.get("fun_bonus_amount"))
        else:
            bonus = 0.0
        allowance = fun_allowance + bonus

        # ── Streaks (current via gamification, best like the page) ─────────
        streak = get_logging_streak(dfe)
        best = 0
        if not dfe.empty and "date" in dfe.columns:
            days = sorted({d.date() for d in dfe["date"].dropna()})
            current = 0
            previous = None
            for day in days:
                current = current + 1 if (previous is not None and
                                          (day - previous).days == 1) else 1
                best = max(best, current)
                previous = day

        # ── Locked-badge progress hints (page lines 238-260, verbatim) ─────
        hints: dict[str, str] = {}
        n_exp = len(dfe)
        hints["first_expense"] = f"{min(n_exp, 1)}/1"
        hints["expenses_50"] = f"{min(n_exp, 50)}/50"
        hints["expenses_200"] = f"{min(n_exp, 200)}/200"
        hints["week_streak"] = f"{min(streak, 7)}/7"
        hints["month_streak"] = f"{min(streak, 30)}/30"
        if not dfe.empty and "category" in dfe.columns:
            hints["category_explorer"] = f"{min(int(dfe['category'].nunique()), 10)}/10"
        hints["first_income"] = f"{min(len(dfi), 1)}/1"
        if not dfi.empty and "income_type" in dfi.columns:
            for milestone_id, income_type in (("first_salary", "Salary"),
                                              ("first_bonus", "Bonus / Raise"),
                                              ("first_hourly", "Hourly")):
                hints[milestone_id] = (
                    f"{min(int((dfi['income_type'] == income_type).sum()), 1)}/1")
        hints["first_budget"] = f"{min(len(dfb), 1)}/1"
        balance = 0.0
        if not dfs.empty and "balance_eur" in dfs.columns:
            values = dfs["balance_eur"].dropna()
            balance = float(values.max()) if not values.empty else 0.0
        for milestone_id, cap in (("saver_100", 100), ("saver_1000", 1000),
                                  ("saver_10000", 10000)):
            hints[milestone_id] = f"{min(balance / cap, 1.0):.0%}"

        badges = [
            BadgeCard(
                id=m["id"],
                title=str(m["title"]),
                icon=str(m["icon"]),
                desc=str(m["desc"]),
                reward_eur=_number(m.get("reward")),
                earned=m["id"] in earned_ids,
                earned_at=_as_datetime(earned_dates.get(m["id"])),
                progress_hint=(None if m["id"] in earned_ids
                               else hints.get(m["id"])),
            )
            for m in MILESTONES
        ]

        # Recent unlocks: the persisted dates, newest first, catalog members
        # only (the legacy feed skips unknown milestone ids), capped at 6.
        recent = sorted(earned_dates.items(), key=lambda item: utc_ts(item[1]),
                        reverse=True)[:_RECENT_UNLOCK_CAP]
        recent_unlocks = [
            UnlockItem(id=milestone_id,
                       title=str(MILESTONE_INDEX[milestone_id]["title"]),
                       icon=str(MILESTONE_INDEX[milestone_id]["icon"]),
                       earned_at=_as_datetime(when))
            for milestone_id, when in recent
            if milestone_id in MILESTONE_INDEX
        ]

        # ── Custom milestones: READ-ONLY projection ─────────────────────────
        ms_rows = db.get_custom_milestones(uid)
        custom_items: list[CustomMilestoneItem] = []
        if not ms_rows.empty:
            for _, row in ms_rows.iterrows():
                metric = str(row["metric"])
                value = custom_metric_value(metric, dfe, dfi, dfs)
                target = _number(row["target"])
                achieved = bool(pd.notna(row.get("achieved_at")))
                custom_items.append(CustomMilestoneItem(
                    id=str(row["id"]),
                    title=str(row.get("title") or ""),
                    metric=metric,
                    metric_label=CUSTOM_METRIC_LABELS.get(metric, metric),
                    target=target,
                    reward_eur=_number(row.get("reward")),
                    value=value,
                    progress=min(max(value / target, 0.0), 1.0)
                    if target > 0 else 0.0,
                    achieved=achieved,
                    achieved_at=_as_datetime(row.get("achieved_at")),
                    revision=milestone_revisions.get(row["id"], ""),
                ))

        return RewardsResponse(
            as_of=today,
            fun_money=FunMoneyBlock(
                spent_eur=fun_month,
                allowance_eur=allowance,
                bonus_eur=bonus,
                # progress_ratio returns 0.0 for a non-positive allowance —
                # exactly the legacy "set your allowance" case.
                progress_ratio=progress_ratio(fun_month, allowance),
                base_eur=fun_allowance,
                categories=fun_cats,
                category_options=list(dict.fromkeys(
                    [*db.effective_taxonomy(uid)[0], *fun_cats])),
                queued_bonuses=[
                    QueuedBonus(month=month, amount_eur=_number(amount))
                    for month, amount in sorted(bonuses_map.items())
                    if month > month_key and _number(amount) > 0],
                revision=rewards_commands.fun_revision(settings),
            ),
            streak=streak,
            best_streak=best,
            milestones=MilestonesBlock(
                catalog_total=len(MILESTONES),
                earned_count=len(earned_ids),
                earned=[
                    EarnedMilestoneRef(
                        id=m["id"],
                        earned_at=_as_datetime(earned_dates.get(m["id"])),
                    )
                    for m in earned
                ],
                next_hint=_next_milestone_hint(dfe, earned_ids),
            ),
            badges=badges,
            recent_unlocks=recent_unlocks,
            custom_milestones=custom_items,
            metrics=[MetricOption(id=metric, label=label)
                     for metric, label in CUSTOM_METRIC_LABELS.items()],
        )

    @router.post("/rewards/check", response_model=AwardsResponse,
                 responses=_CREATE_ERRORS, tags=["rewards"])
    def check(user: dict[str, Any] = Depends(require_csrf)):
        return {"awarded": rewards_commands.award_due(int(user["user_id"]))}

    @router.post("/rewards/fun-money", response_model=MutationResponse,
                 responses=_WRITE_ERRORS, tags=["rewards"])
    def save_fun_money(body: FunMoneyInput, if_match: str | None = _IF_MATCH,
                       idempotency_key: str | None = _KEY,
                       user: dict[str, Any] = Depends(require_csrf)):
        return _response(rewards_commands.save_fun_money(
            int(user["user_id"]), body.amount_eur, body.categories,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/rewards/milestones", response_model=MutationResponse,
                 responses=_CREATE_ERRORS, tags=["rewards"])
    def add_milestone(body: MilestoneInput, idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(rewards_commands.add_milestone(
            int(user["user_id"]), **body.model_dump(),
            idempotency_key=idempotency_key))

    @router.delete("/rewards/milestones/{milestone_id}",
                   response_model=MutationResponse, responses=_WRITE_ERRORS,
                   tags=["rewards"])
    def delete_milestone(milestone_id: str, if_match: str | None = _IF_MATCH,
                         idempotency_key: str | None = _KEY,
                         user: dict[str, Any] = Depends(require_csrf)):
        return _response(rewards_commands.delete_milestone(
            int(user["user_id"]), milestone_id, if_match=if_match,
            idempotency_key=idempotency_key))

    api.include_router(router)
