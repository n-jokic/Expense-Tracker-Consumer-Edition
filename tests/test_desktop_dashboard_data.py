from datetime import date
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import db
from auth import hash_password
from server.desktop.dashboard_data import (
    DashboardQueryUnsupported, _dashboard_panels, _validate_output_rows, execute_query,
    register_dashboard_data_routes,
)
from server.desktop.dashboard import DashboardQuery


def _user(suffix: str) -> int:
    username = f"dashboard_data_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int, csrf: bool = False) -> TestClient:
    app = FastAPI()
    principal = lambda: {"user_id": user_id}
    register_dashboard_data_routes(app, principal, principal)
    return TestClient(app)


def test_execute_query_groups_filters_and_bounds_expenses():
    import pandas as pd

    frame = pd.DataFrame([
        {"date": pd.Timestamp("2026-08-01"), "category": "Food",
         "description": "Lunch", "amount_eur": 20},
        {"date": pd.Timestamp("2026-08-02"), "category": "Food",
         "description": "Dinner", "amount_eur": 30},
        {"date": pd.Timestamp("2026-08-03"), "category": "Travel",
         "description": "Train", "amount_eur": 50},
    ])
    query = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["category"],
        filters=[{"field": "category", "operator": "equals", "value": "Food"}],
        limit=1,
    )
    assert execute_query(query, frame) == [{"category": "Food", "expense.total": 50.0}]


def test_dashboard_data_rejects_an_invalid_panel_instead_of_skipping_it():
    valid = {
        "id": str(uuid4()), "title": "Valid", "visualization": "Table", "format": "AUTO",
        "query": {"dataset": "EXPENSES", "metric": "expense.total"},
    }
    with pytest.raises(ValueError):
        _dashboard_panels({"schema_version": 1, "panels": [valid, {"id": str(uuid4())}]})


def test_panel_output_validation_enforces_row_and_scalar_bounds():
    with pytest.raises(ValueError):
        _validate_output_rows([{} for _ in range(501)])
    with pytest.raises(ValueError):
        _validate_output_rows([{"value": {"not": "a scalar"}}])


def test_dashboard_preview_and_data_are_user_scoped():
    db.init_db()
    first, second = _user("first"), _user("second")
    try:
        db.add_expense(first, {
            "date": date(2026, 8, 1), "category": "Food",
            "description": "Private", "amount_eur": 25,
        })
        db.add_expense(second, {
            "date": date(2026, 8, 1), "category": "Food",
            "description": "Other", "amount_eur": 100,
        })
        dashboard_id = "dashboard-data-first"
        panel_id = str(uuid4())
        with db.get_session() as session:
            session.add(db.Dashboard(
                id=dashboard_id, user_id=first, name="Spending",
                scope="PERSONAL", definition_json={
                    "schema_version": 1, "panels": [{
                        "id": panel_id, "title": "By category",
                        "visualization": "Table", "format": "currency",
                        "query": {
                            "dataset": "EXPENSES", "metric": "expense.total",
                            "dimensions": ["category"],
                        },
                    }],
                }, definition_version=1, revision=1,
            ))
        with _client(first) as client:
            preview = client.post("/api/web/v1/panel-previews", json={
                "title": "Preview",
                "query": {
                    "dataset": "EXPENSES", "metric": "expense.total",
                    "dimensions": ["category"],
                },
            })
            data = client.get(f"/api/web/v1/dashboards/{dashboard_id}/data")
        assert preview.status_code == 200
        assert preview.json()["rows"] == [{"category": "Food", "expense.total": 25.0}]
        assert data.status_code == 200
        assert data.json()["panels"][0]["rows"] == [
            {"category": "Food", "expense.total": 25.0},
        ]
        with _client(second) as client:
            assert client.get(f"/api/web/v1/dashboards/{dashboard_id}/data").status_code == 404
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_dashboard_preview_rejects_unsupported_dataset():
    db.init_db()
    user_id = _user("unsupported")
    try:
        with _client(user_id) as client:
            response = client.post("/api/web/v1/panel-previews", json={
                "query": {"dataset": "INCOME", "metric": "income.total"},
            })
        assert response.status_code == 422
    finally:
        db.delete_user_account(user_id)


def test_dashboard_panels_merge_filters_and_inherit_dashboard_period():
    panel_id = str(uuid4())
    panels = _dashboard_panels({
        "schema_version": 1,
        "period": {"mode": "CUSTOM", "start": "2026-08-01", "end": "2026-08-03"},
        "filters": [
            {"field": "category", "operator": "equals", "value": "Food"},
            {"field": "currency", "operator": "equals", "value": "EUR"},
        ],
        "panels": [{
            "id": panel_id,
            "title": "Scoped spending",
            "visualization": "Table",
            "format": "AUTO",
            "query": {
                "dataset": "EXPENSES",
                "metric": "expense.total",
                "dimensions": ["category"],
                "filters": [{
                    "field": "category", "operator": "equals", "value": "Query",
                }],
            },
            "filter_overrides": [{
                "field": "category", "operator": "equals", "value": "Panel",
            }],
        }],
    })

    query = panels[0][2]
    assert [(item.field, item.value) for item in query.filters] == [
        ("currency", "EUR"), ("category", "Panel"),
    ]
    assert query.period.mode == "CUSTOM"
    assert query.period.start == "2026-08-01"
    assert query.period.end == "2026-08-03"


@pytest.mark.parametrize(("metric", "expected"), [
    ("expense.total", 20.0),
    ("expense.count", 1),
])
def test_execute_query_applies_custom_period_with_half_open_end(metric, expected):
    import pandas as pd

    frame = pd.DataFrame([
        {"date": pd.Timestamp("2026-08-01"), "category": "Food", "amount_eur": 10},
        {"date": pd.Timestamp("2026-08-02"), "category": "Food", "amount_eur": 20},
        {"date": pd.Timestamp("2026-08-03"), "category": "Food", "amount_eur": 30},
    ])
    query = DashboardQuery(
        dataset="EXPENSES", metric=metric,
        period={"mode": "CUSTOM", "start": "2026-08-02", "end": "2026-08-03"},
    )

    assert execute_query(query, frame) == [{metric: expected}]


@pytest.mark.parametrize(("mode", "expected"), [
    ("CURRENT", 10.0),
    ("PREVIOUS", 20.0),
])
def test_execute_query_applies_relative_periods(monkeypatch, mode, expected):
    import pandas as pd

    from domain.periods import Period
    periods = {
        "current": Period(date(2026, 8, 1), date(2026, 9, 1)),
        "previous": Period(date(2026, 7, 1), date(2026, 8, 1)),
    }
    monkeypatch.setattr(
        "server.desktop.dashboard_data.month_period",
        lambda name: periods[name],
    )
    frame = pd.DataFrame([
        {"date": pd.Timestamp("2026-07-15"), "amount_eur": 20},
        {"date": pd.Timestamp("2026-08-15"), "amount_eur": 10},
    ])
    query = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", period={"mode": mode},
    )

    assert execute_query(query, frame) == [{"expense.total": expected}]


@pytest.mark.parametrize(("override", "kind", "value"), [
    ({"comparison": "PREVIOUS_PERIOD"}, "comparison", "PREVIOUS_PERIOD"),
    ({"dimensions": ["account"]}, "dimension", "account"),
    ({"filters": [{
        "field": "account_id", "operator": "equals", "value": "account",
    }]}, "filter_field", "account_id"),
])
def test_panel_preview_rejects_unsupported_semantics_before_expense_read(
    monkeypatch, override, kind, value,
):
    reads = []

    def record_read(*args, **kwargs):
        reads.append((args, kwargs))
        import pandas as pd
        return pd.DataFrame()

    monkeypatch.setattr(db, "get_expenses", record_read)
    query = {"dataset": "EXPENSES", "metric": "expense.total", **override}
    with _client(1) as client:
        response = client.post("/api/web/v1/panel-previews", json={"query": query})

    assert response.status_code == 422
    assert not reads
    error = response.json()["detail"]
    assert error["code"] == "DASHBOARD_QUERY_UNSUPPORTED"
    assert error["details"] == {"kind": kind, "value": value}


def test_panel_preview_rejects_malformed_month_filter_before_expense_read(monkeypatch):
    reads = []

    def record_read(*args, **kwargs):
        reads.append((args, kwargs))
        import pandas as pd
        return pd.DataFrame()

    monkeypatch.setattr(db, "get_expenses", record_read)
    with _client(1) as client:
        response = client.post("/api/web/v1/panel-previews", json={
            "query": {
                "dataset": "EXPENSES", "metric": "expense.total",
                "filters": [{
                    "field": "month", "operator": "equals", "value": "not-a-month",
                }],
            },
        })

    assert response.status_code == 422
    assert not reads
    error = response.json()["detail"]
    assert error["code"] == "DASHBOARD_QUERY_INVALID"
    assert "YYYY-MM" in error["message"]


def test_personal_member_dimension_is_rejected_before_expense_read(monkeypatch):
    reads = []

    def record_read(*args, **kwargs):
        reads.append((args, kwargs))
        raise AssertionError("personal member queries must be rejected before fetch")

    monkeypatch.setattr(db, "get_expenses", record_read)
    with _client(1) as client:
        response = client.post("/api/web/v1/panel-previews", json={
            "query": {
                "dataset": "EXPENSES", "metric": "expense.total",
                "dimensions": ["member"],
            },
        })

    assert response.status_code == 422
    assert not reads
    error = response.json()["detail"]
    assert error["code"] == "DASHBOARD_QUERY_UNSUPPORTED"
    assert error["details"] == {"kind": "dimension", "value": "member"}


def test_execute_query_groups_household_member_identity_when_present():
    import pandas as pd

    frame = pd.DataFrame([
        {"member": "Alex", "amount_eur": 20},
        {"member": "Sam", "amount_eur": 35},
        {"member": "Alex", "amount_eur": 5},
    ])
    query = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["member"],
    )

    assert execute_query(query, frame) == [
        {"member": "Sam", "expense.total": 35.0},
        {"member": "Alex", "expense.total": 25.0},
    ]


def test_execute_query_uses_canonical_merchant_for_grouping_and_filtering():
    import pandas as pd

    frame = pd.DataFrame([
        {"description": "LIDL SRBIJA DOO BEOGRAD", "suggest_merchant": "lidl",
         "amount_eur": 12},
        {"description": "LIDL #0183", "suggest_merchant": "lidl",
         "amount_eur": 8},
        {"description": "LIDL SRBIJA DOO BEOGRAD", "suggest_merchant": "other",
         "amount_eur": 5},
    ])
    grouped = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["merchant"],
    )
    filtered = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["merchant"],
        filters=[{"field": "merchant", "operator": "equals", "value": "lidl"}],
    )

    assert execute_query(grouped, frame) == [
        {"merchant": "lidl", "expense.total": 20.0},
        {"merchant": "other", "expense.total": 5.0},
    ]
    assert execute_query(filtered, frame) == [
        {"merchant": "lidl", "expense.total": 20.0},
    ]


def test_execute_query_keeps_missing_canonical_merchants_unclassified():
    import pandas as pd

    frame = pd.DataFrame([
        {"description": "LIDL SRBIJA DOO BEOGRAD", "suggest_merchant": None,
         "amount_eur": 10},
        {"description": "Lidl", "suggest_merchant": "lidl", "amount_eur": 20},
    ])
    grouped = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["merchant"],
    )
    description_filter = DashboardQuery(
        dataset="EXPENSES", metric="expense.total",
        filters=[{
            "field": "merchant", "operator": "equals",
            "value": "LIDL SRBIJA DOO BEOGRAD",
        }],
    )

    assert execute_query(grouped, frame) == [
        {"merchant": "lidl", "expense.total": 20.0},
        {"merchant": "", "expense.total": 10.0},
    ]
    assert execute_query(description_filter, frame) == []


def test_execute_query_rejects_missing_canonical_merchant_column():
    import pandas as pd

    query = DashboardQuery(
        dataset="EXPENSES", metric="expense.total", dimensions=["merchant"],
    )
    with pytest.raises(DashboardQueryUnsupported) as error:
        execute_query(query, pd.DataFrame({
            "description": ["LIDL SRBIJA DOO BEOGRAD"], "amount_eur": [10],
        }))

    assert error.value.details == {"kind": "dimension", "value": "merchant"}


def test_dashboard_data_preserves_personal_and_household_scope():
    db.init_db()
    owner, member, outsider = (_user("scope-owner"), _user("scope-member"),
                               _user("scope-outsider"))
    try:
        household_id, invite_code = db.create_household(owner, "Dashboard household")
        assert db.join_household(member, invite_code)
        db.add_expense(owner, {
            "date": date(2026, 8, 1), "category": "Food",
            "description": "Owner", "amount_eur": 25,
        })
        db.add_expense(member, {
            "date": date(2026, 8, 1), "category": "Food",
            "description": "Member", "amount_eur": 75,
        })
        db.add_expense(outsider, {
            "date": date(2026, 8, 1), "category": "Food",
            "description": "Outsider", "amount_eur": 100,
        })
        dashboard_id = str(uuid4())
        panel_id = str(uuid4())
        member_panel_id = str(uuid4())
        with db.get_session() as session:
            session.add(db.Dashboard(
                id=dashboard_id, user_id=owner, name="Household spending",
                scope="HOUSEHOLD", household_id=household_id,
                definition_json={
                    "schema_version": 1, "panels": [
                        {
                            "id": panel_id, "title": "Total", "visualization": "KPI",
                            "format": "CURRENCY",
                            "query": {"dataset": "EXPENSES", "metric": "expense.total"},
                        },
                        {
                            "id": member_panel_id, "title": "By member",
                            "visualization": "Table", "format": "AUTO",
                            "query": {
                                "dataset": "EXPENSES", "metric": "expense.total",
                                "dimensions": ["member"],
                            },
                        },
                    ],
                }, definition_version=1, revision=1,
            ))

        with _client(member) as client:
            shared = client.get(f"/api/web/v1/dashboards/{dashboard_id}/data")
        with _client(outsider) as client:
            denied = client.get(f"/api/web/v1/dashboards/{dashboard_id}/data")

        assert shared.status_code == 200
        assert shared.json()["panels"][0]["rows"] == [{"expense.total": 100.0}]
        assert shared.json()["panels"][1]["rows"] == [
            {"member": "dashboard_data_scope-member", "expense.total": 75.0},
            {"member": "dashboard_data_scope-owner", "expense.total": 25.0},
        ]
        assert denied.status_code == 404
    finally:
        for user_id in (member, outsider, owner):
            db.delete_user_account(user_id)
