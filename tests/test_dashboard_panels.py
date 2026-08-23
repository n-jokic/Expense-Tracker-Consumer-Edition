import uuid

import pytest

from auth import hash_password
from db import create_user, delete_user_account, init_db
from services.dashboard_panels import (
    MAX_PANELS,
    delete_dashboard_panel,
    load_dashboard_panels,
    move_dashboard_panel,
    panel_from_tool_call,
    save_dashboard_panel,
)


@pytest.fixture()
def panel_user():
    init_db()
    suffix = uuid.uuid4().hex[:8]
    user_id = create_user(f"panels_{suffix}", f"panels_{suffix}@example.com",
                          hash_password("Passw0rd!"), "Panels")
    yield user_id
    delete_user_account(user_id)


def _preview(title="Spending by month"):
    return {
        "title": title, "recipe": "spending_trend", "visualization": "line",
        "period_mode": "dashboard", "limit": 12,
    }


def test_panel_from_tool_call_accepts_only_canonical_allowlisted_chart():
    tc = {
        "tool": "spending_series", "arguments": {"months": 12},
        "result": {
            "series": [{"month": "2026-01", "amount_eur": 12.5}],
            "_chart": {"type": "line", "title": "Spending by month",
                       "x": "month", "y": "amount_eur"},
        },
    }
    assert panel_from_tool_call(tc) == _preview()
    tc["tool"] = "execute_sql"
    assert panel_from_tool_call(tc) is None


@pytest.mark.parametrize("bad", [
    {**_preview(), "recipe": "arbitrary_sql"},
    {**_preview(), "period_mode": "all_time"},
    {**_preview(), "title": "<script>alert(1)</script>"},
    {**_preview(), "sql": "SELECT * FROM expenses"},
])
def test_save_rejects_untrusted_panel_specs(panel_user, bad):
    with pytest.raises(ValueError):
        save_dashboard_panel(panel_user, bad)
    assert load_dashboard_panels(panel_user) == []


def test_save_is_idempotent_owner_scoped_and_delete_is_exact(panel_user):
    suffix = uuid.uuid4().hex[:8]
    other = create_user(f"panels2_{suffix}", f"panels2_{suffix}@example.com",
                        hash_password("Passw0rd!"), "Panels2")
    first = save_dashboard_panel(panel_user, _preview())
    assert save_dashboard_panel(panel_user, _preview()) == first
    assert len(load_dashboard_panels(panel_user)) == 1
    assert load_dashboard_panels(other) == []
    assert not delete_dashboard_panel(other, first["id"])
    assert load_dashboard_panels(panel_user) == [first]
    assert delete_dashboard_panel(panel_user, first["id"])
    assert load_dashboard_panels(panel_user) == []
    delete_user_account(other)


def test_panel_count_is_bounded(panel_user):
    for index in range(MAX_PANELS):
        save_dashboard_panel(panel_user, _preview(f"Panel {index}"))
    with pytest.raises(ValueError, match="up to"):
        save_dashboard_panel(panel_user, _preview("One too many"))
    assert len(load_dashboard_panels(panel_user)) == MAX_PANELS


def test_panel_order_moves_atomically_and_is_owner_scoped(panel_user):
    suffix = uuid.uuid4().hex[:8]
    other = create_user(f"panels3_{suffix}", f"panels3_{suffix}@example.com",
                        hash_password("Passw0rd!"), "Panels3")
    first = save_dashboard_panel(panel_user, _preview("First"))
    second = save_dashboard_panel(panel_user, _preview("Second"))
    third = save_dashboard_panel(panel_user, _preview("Third"))

    assert not move_dashboard_panel(panel_user, first["id"], "up")
    assert move_dashboard_panel(panel_user, second["id"], "up")
    assert [p["title"] for p in load_dashboard_panels(panel_user)] == [
        "Second", "First", "Third"]
    assert move_dashboard_panel(panel_user, second["id"], "down")
    assert [p["title"] for p in load_dashboard_panels(panel_user)] == [
        "First", "Second", "Third"]
    assert not move_dashboard_panel(panel_user, third["id"], "down")
    assert not move_dashboard_panel(other, second["id"], "up")
    assert not move_dashboard_panel(panel_user, "not-a-uuid", "up")
    assert not move_dashboard_panel(panel_user, first["id"], "sideways")
    assert [p["title"] for p in load_dashboard_panels(panel_user)] == [
        "First", "Second", "Third"]
    delete_user_account(other)
