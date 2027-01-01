"""Wave 5G unit G5 — desktop Rewards read surface (GET /api/web/v1/rewards).

Bare-app FastAPI tests mirroring tests/test_desktop_wealth.py: the route
module (server/desktop/rewards.py) is registered on a stub app with a stub
principal; reads carry no CSRF dependency; pydantic rejections use the
project VALIDATION_ERROR envelope.

All data is seeded through REAL paths (services.commands add_expense/
add_income, db.record_milestones — the storage write the production award
flow calls, db.add_custom_milestone/mark_custom_milestone_achieved — the
legacy custom-milestone storage truth, db.save_settings for the non-secret
fun-money settings exactly like tests/test_desktop_settings.py) so every
pinned number is the one the legacy math produces. The unauthenticated 401
and the 405 wrong-method envelope run against the REAL desktop app (the
bare app's stub principal cannot produce a 401 and routing 405s only use
the project envelope behind the real app's handlers).
"""

from datetime import date, datetime, timedelta

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import services.commands as cmd
from auth import hash_password
from domain.errors import validation_error as _validation_error

TODAY = date.today()
_MONTH_KEY = f"{TODAY.year:04d}-{TODAY.month:02d}"

_TOP_FIELDS = {"as_of", "fun_money", "streak", "best_streak", "milestones",
               "badges", "recent_unlocks", "custom_milestones", "metrics"}
_FUN_FIELDS = {"spent_eur", "allowance_eur", "bonus_eur", "progress_ratio",
               "base_eur", "categories", "category_options", "queued_bonuses",
               "revision"}
_MILESTONES_FIELDS = {"catalog_total", "earned_count", "earned", "next_hint"}
_EARNED_FIELDS = {"id", "earned_at"}
_BADGE_FIELDS = {"id", "title", "icon", "desc", "reward_eur", "earned",
                 "earned_at", "progress_hint"}
_UNLOCK_FIELDS = {"id", "title", "icon", "earned_at"}
_CUSTOM_FIELDS = {"id", "title", "metric", "metric_label", "target",
                  "reward_eur", "value", "progress", "achieved", "achieved_at",
                  "revision"}


def _user(suffix: str) -> int:
    username = f"rewards_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    from server.desktop.rewards import register_rewards_routes
    register_rewards_routes(app, web_current_user, web_current_user)
    return TestClient(app)


def _expense(user_id, description="Coffee", amount_eur=4.5,
             category="Groceries", d=None):
    return cmd.add_expense(user_id, description=description,
                           amount_eur=amount_eur, category=category,
                           date=d or TODAY)


def _income(user_id, source="Salary", amount_eur=2000.0, d=None):
    return cmd.add_income(user_id, source=source, amount_eur=amount_eur,
                          income_type=source, date=d or TODAY)


# ── Fresh-user empty state + the closed key set ──────────────────────────────

def test_rewards_fresh_user_empty_state_and_closed_key_sets():
    db.init_db()
    user_id = _user("empty")
    try:
        with _client(user_id) as client:
            response = client.get("/api/web/v1/rewards")
        assert response.status_code == 200
        body = response.json()

        # closed key sets, top level and every nested block
        assert set(body) == _TOP_FIELDS
        assert body["as_of"] == TODAY.isoformat()
        assert set(body["fun_money"]) == _FUN_FIELDS
        assert set(body["milestones"]) == _MILESTONES_FIELDS
        for badge in body["badges"]:
            assert set(badge) == _BADGE_FIELDS
        for unlock in body["recent_unlocks"]:
            assert set(unlock) == _UNLOCK_FIELDS
        for custom in body["custom_milestones"]:
            assert set(custom) == _CUSTOM_FIELDS

        # empty state: default settings mean no allowance and nothing spent
        assert body["fun_money"]["spent_eur"] == 0.0
        assert body["fun_money"]["allowance_eur"] == 0.0
        assert body["fun_money"]["bonus_eur"] == 0.0
        assert body["fun_money"]["progress_ratio"] == 0.0
        assert body["streak"] == 0
        assert body["best_streak"] == 0

        # the full catalog ships locked, nothing earned, hint still guides
        from gamification import MILESTONES
        assert body["milestones"]["catalog_total"] == len(MILESTONES)
        assert body["milestones"]["earned_count"] == 0
        assert body["milestones"]["earned"] == []
        assert body["milestones"]["next_hint"] == \
            "Log your first expense to earn your first badge! 🎯"
        assert len(body["badges"]) == len(MILESTONES)
        assert all(badge["earned"] is False for badge in body["badges"])
        assert all(badge["earned_at"] is None for badge in body["badges"])
        # locked hints exactly as the legacy page computes them on a fresh
        # account; badges whose hint derives from NON-empty frames
        # (category_explorer, the income-type trio) and badges without a
        # counter (budget_keeper & co) ship without one
        hints_expected = {
            "first_expense": "0/1", "expenses_50": "0/50",
            "expenses_200": "0/200", "week_streak": "0/7",
            "month_streak": "0/30", "first_income": "0/1",
            "first_budget": "0/1", "saver_100": "0%", "saver_1000": "0%",
            "saver_10000": "0%",
        }
        by_id = {badge["id"]: badge for badge in body["badges"]}
        for mid, hint in hints_expected.items():
            assert by_id[mid]["progress_hint"] == hint, mid
        for mid in ("category_explorer", "first_salary", "first_bonus",
                    "first_hourly", "budget_keeper", "debt_free"):
            assert by_id[mid]["progress_hint"] is None, mid
        assert by_id["first_expense"]["desc"] == "Logged your first expense"
        assert body["recent_unlocks"] == []
        assert body["custom_milestones"] == []
    finally:
        db.delete_user_account(user_id)


# ── Earned milestones with persisted earned_at dates + streak math ───────────

def test_rewards_earned_milestones_carry_persisted_earned_at_and_streak():
    db.init_db()
    user_id = _user("earned")
    try:
        _expense(user_id)                                   # first_expense
        _income(user_id, source="Salary", amount_eur=2000.0)  # first_income+salary
        yesterday = TODAY - timedelta(days=1)
        # On the first of a month, yesterday is in the month before. Without an
        # Entertainment expense there, no_luxury_month would be earned too.
        _expense(user_id, description="Yesterday cinema", category="Entertainment", d=yesterday)
        # persist the unlocks through the award flow's storage write so the
        # wall can show earned dates (gamification.award_new_milestones calls
        # exactly this)
        db.record_milestones(user_id, ["first_expense", "first_income",
                                       "first_salary"])
        with _client(user_id) as client:
            body = client.get("/api/web/v1/rewards").json()

        assert body["milestones"]["earned_count"] == 3
        earned = body["milestones"]["earned"]
        assert [item["id"] for item in earned] == [
            "first_expense", "first_income", "first_salary"]

        # the wall's earned dates are the PERSISTED UserMilestone rows (the
        # wire serializes the aware-UTC stamps with a Z suffix)
        with db.get_session() as session:
            rows = (session.query(db.UserMilestone)
                    .filter(db.UserMilestone.user_id == user_id).all())
        stored = {r.milestone_id: r.earned_at for r in rows}
        for item in earned:
            assert datetime.fromisoformat(
                item["earned_at"].replace("Z", "+00:00")) == stored[item["id"]]
            date.fromisoformat(item["earned_at"][:10])

        # wall flags + locked hints flip with the earned set
        by_id = {badge["id"]: badge for badge in body["badges"]}
        assert by_id["first_expense"]["earned"] is True
        assert by_id["first_expense"]["progress_hint"] is None
        assert by_id["expenses_50"]["earned"] is False
        assert by_id["expenses_50"]["progress_hint"] == "2/50"
        assert by_id["week_streak"]["progress_hint"] == "2/7"
        assert by_id["first_salary"]["earned"] is True
        assert by_id["first_salary"]["reward_eur"] == 0.0   # no reward entry
        assert by_id["raise_earned"]["earned"] is False     # a DIFFERENT badge
        assert by_id["raise_earned"]["reward_eur"] == 20.0
        assert by_id["saver_100"]["progress_hint"] == "0%"

        # streak: today + yesterday -> current 2, best 2
        assert body["streak"] == 2
        assert body["best_streak"] == 2

        # recent unlocks: the persisted unlocks only (<=6), each dated from
        # its UserMilestone row (same-timestamp rows keep no guaranteed order)
        assert {item["id"] for item in body["recent_unlocks"]} == {
            "first_expense", "first_income", "first_salary"}
        for item in body["recent_unlocks"]:
            assert datetime.fromisoformat(
                item["earned_at"].replace("Z", "+00:00")) == stored[item["id"]]

        # the next hint moves past the first-expense nudge
        assert body["milestones"]["next_hint"] == \
            "10+ coffee & snack runs in a month earn the Caffeine Addict badge ☕"
    finally:
        db.delete_user_account(user_id)


# ── Fun-money month math: pool inclusion, exclusion, bonus, ratio ────────────

def test_rewards_fun_money_month_math_with_bonus_and_clamped_progress():
    db.init_db()
    user_id = _user("funmath")
    try:
        db.save_settings(user_id, {"fun_money": 100.0,
                                   "fun_bonuses": {_MONTH_KEY: 20.0}})
        _expense(user_id, description="Cinema", amount_eur=40.0,
                 category="Entertainment")            # in the default pool
        _expense(user_id, description="Groceries run", amount_eur=90.0,
                 category="Groceries")                # NOT in the pool
        with _client(user_id) as client:
            body = client.get("/api/web/v1/rewards").json()

        assert body["fun_money"]["spent_eur"] == 40.0     # non-fun excluded
        assert body["fun_money"]["bonus_eur"] == 20.0     # active month bonus
        assert body["fun_money"]["allowance_eur"] == 120.0  # 100 + 20
        assert body["fun_money"]["progress_ratio"] == 40.0 / 120.0

        # overdrawn fun money clamps to 1.0 (utils.progress_ratio semantics)
        db.save_settings(user_id, {"fun_money": 10.0, "fun_bonuses": {}})
        with _client(user_id) as client:
            clamped = client.get("/api/web/v1/rewards").json()
        assert clamped["fun_money"]["spent_eur"] == 40.0
        assert clamped["fun_money"]["allowance_eur"] == 10.0
        assert clamped["fun_money"]["bonus_eur"] == 0.0
        assert clamped["fun_money"]["progress_ratio"] == 1.0

        # legacy fallback: a fun_bonus_month/fun_bonus_amount pair counts as
        # the bonus when it names the current month
        db.save_settings(user_id, {"fun_bonus_amount": 5.0,
                                   "fun_bonus_month": _MONTH_KEY})
        with _client(user_id) as client:
            legacy = client.get("/api/web/v1/rewards").json()
        assert legacy["fun_money"]["bonus_eur"] == 5.0
        assert legacy["fun_money"]["allowance_eur"] == 15.0

        # a bonus named for a DIFFERENT month is not active now
        db.save_settings(user_id, {"fun_bonus_month": "2000-01"})
        with _client(user_id) as client:
            stale = client.get("/api/web/v1/rewards").json()
        assert stale["fun_money"]["bonus_eur"] == 0.0
        assert stale["fun_money"]["allowance_eur"] == 10.0
        assert stale["fun_money"]["progress_ratio"] == 1.0
    finally:
        db.delete_user_account(user_id)


# ── Custom milestones: read-only projection with live metric values ─────────

def test_rewards_custom_milestones_read_only_with_metric_values():
    db.init_db()
    user_id = _user("custom")
    try:
        _expense(user_id, description="Snack", amount_eur=3.0)
        _expense(user_id, description="Second", amount_eur=2.0,
                 category="Entertainment")
        db.add_custom_milestone(user_id, {
            "title": "Log two expenses", "metric": "expenses_count",
            "target": 2.0, "reward": 5.0,
        })
        # reach the FIRST milestone through the real award path — it persists
        # achieved_at and queues the reward (next month's fun money, which
        # this test never pins)
        from gamification import award_custom_milestones
        newly, reward = award_custom_milestones(
            user_id, db.get_expenses(user_id), db.get_income(user_id),
            db.get_savings(user_id), db.get_settings(user_id))
        assert [str(row["title"]) for row in newly] == ["Log two expenses"]
        assert reward == 5.0

        # the SECOND milestone is created AFTER the award pass: its balance
        # already clears the target, but the award flow never ran for it —
        # achieved stays False (awarded ONCE semantics)
        _income(user_id, source="Salary", amount_eur=500.0)
        cmd.deposit_to_goal(user_id, "Car", 150.0, entry_date=TODAY)
        db.add_custom_milestone(user_id, {
            "title": "Save a buffer", "metric": "savings_balance",
            "target": 100.0, "reward": 20.0,
        })

        with _client(user_id) as client:
            body = client.get("/api/web/v1/rewards").json()

        customs = body["custom_milestones"]
        assert [row["title"] for row in customs] == [
            "Log two expenses", "Save a buffer"]
        assert customs[0]["metric"] == "expenses_count"
        assert customs[0]["metric_label"] == "Expenses logged (count)"
        assert customs[0]["value"] == 2.0
        assert customs[0]["target"] == 2.0
        assert customs[0]["progress"] == 1.0
        assert customs[0]["achieved"] is True
        assert customs[0]["reward_eur"] == 5.0
        assert customs[0]["achieved_at"] is not None
        date.fromisoformat(customs[0]["achieved_at"][:10])

        assert customs[1]["metric_label"] == "Savings balance (EUR)"
        assert customs[1]["value"] == 150.0    # max posted balance
        assert customs[1]["progress"] == 1.0   # 150/100 clamped
        assert customs[1]["achieved"] is False
        assert customs[1]["achieved_at"] is None

        # unknown metrics fall back to the raw label, value 0.0
        db.add_custom_milestone(user_id, {
            "title": "Mystery", "metric": "categories_count",
            "target": 3.0, "reward": 1.0,
        })
        with _client(user_id) as client:
            body = client.get("/api/web/v1/rewards").json()
        mystery = body["custom_milestones"][2]
        assert mystery["metric_label"] == "Categories used (count)"
        assert mystery["value"] == 2.0         # Groceries + Entertainment
        assert mystery["progress"] == 2.0 / 3.0
    finally:
        db.delete_user_account(user_id)


# ── Two-user isolation: rewards are strictly per-user ────────────────────────

def test_rewards_two_user_isolation():
    db.init_db()
    first, second = _user("iso-a"), _user("iso-b")
    try:
        db.save_settings(first, {"fun_money": 100.0})
        _expense(first, description="Cinema", amount_eur=60.0,
                 category="Entertainment")
        db.record_milestones(first, ["first_expense"])
        with _client(first) as client:
            body_a = client.get("/api/web/v1/rewards").json()
        with _client(second) as client:
            body_b = client.get("/api/web/v1/rewards").json()

        # A sees her own fun spend and unlock
        assert body_a["fun_money"]["spent_eur"] == 60.0
        assert body_a["fun_money"]["allowance_eur"] == 100.0
        assert body_a["milestones"]["earned_count"] == 1
        assert body_a["milestones"]["earned"][0]["id"] == "first_expense"

        # B's sheet is the fresh-user state — none of A's data leaks
        assert body_b["fun_money"]["spent_eur"] == 0.0
        assert body_b["fun_money"]["allowance_eur"] == 0.0
        assert body_b["milestones"]["earned_count"] == 0
        assert body_b["milestones"]["earned"] == []
        assert body_b["streak"] == 0
        assert body_b["recent_unlocks"] == []
        assert all(badge["earned"] is False for badge in body_b["badges"])
        earned_a = {badge["id"] for badge in body_a["badges"] if badge["earned"]}
        earned_b = {badge["id"] for badge in body_b["badges"] if badge["earned"]}
        assert earned_b.isdisjoint(earned_a)
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


# ── Real-app envelope: unauthenticated 401 + wrong-method 405 ────────────────

def test_rewards_on_real_app_requires_auth_and_rejects_wrong_method():
    from server.desktop.app import app as desktop_app
    with TestClient(desktop_app) as client:
        unauth = client.get("/api/web/v1/rewards")
        assert unauth.status_code == 401
        assert unauth.json() == {
            "error": {"code": "UNAUTHENTICATED",
                      "message": "Authentication required", "details": None}}

        wrong_method = client.post("/api/web/v1/rewards", json={})
        assert wrong_method.status_code == 405
        assert wrong_method.json() == {
            "error": {"code": "METHOD_NOT_ALLOWED",
                      "message": "Method not allowed", "details": None}}

        delete = client.delete("/api/web/v1/rewards")
        assert delete.status_code == 405
        assert delete.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
