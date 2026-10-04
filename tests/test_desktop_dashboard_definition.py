"""Dashboard definition validation matrix — Wave-6 characterization regen.

The original tests/test_desktop_dashboard_definition.py was destroyed in the
2026-09-07 incident and was never recoverable. This file re-pins the EXISTING
definition contract (domain/dashboard_definition.py, enforced for HTTP callers
by the pydantic validators on server/desktop/dashboard_api.py) as it behaves
TODAY; every message below was probed live against the real desktop app. No
production code was touched.

What is pinned here (complementary to the surviving tests):
* the full rejection matrix over POST /dashboards — each invalid shape must
  answer 422 VALIDATION_ERROR with details[0].loc == ["body",
  "definition_json"] and the EXACT domain message (pydantic prefixes domain
  ValueErrors with "Value error, ");
* canonicalization on accept: enum aliases (visualization/format), UUID
  normalization, query defaults (dimensions/filters/sort [], period
  {"mode": "DASHBOARD"}, comparison "NONE", limit 100), layout "i" keys;
* case sensitivity contrasts: visualization/format accept aliases, while
  query.comparison and sort.direction are exact-match enums;
* non-finite numbers (NaN / Infinity sent as raw JSON literals), deep
  nesting, per-string and total-byte size bounds, unsafe keys/text;
* body-level field pins: name strip/length, definition_version whole-number
  + 1..100 bounds, scope literal.
"""

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from db import create_user, delete_user_account, init_db
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

_DASHBOARDS = "/api/web/v1/dashboards"
_LOC = ["body", "definition_json"]


def _defn(**over):
    definition = {"schema_version": 1, "panels": []}
    definition.update(over)
    return definition


def _panel(**over):
    panel = {"id": str(uuid.uuid4()), "title": "P", "visualization": "KPI",
             "format": "AUTO",
             "query": {"dataset": "EXPENSES", "metric": "expense.total"}}
    panel["query"].update(over.pop("query", {}))
    panel.update(over)
    return panel


def _user(tag: str) -> int:
    username = f"dashdef_w6_{tag}_{uuid.uuid4().hex[:10]}"
    return create_user(username, f"{username}@example.test",
                       hash_password("password123"), f"DashDef {tag}")


def _client_for(user_id: int, username: str) -> tuple[TestClient, str]:
    store = DesktopSessionStore(startup_secret="dashdef-w6-secret")
    client = TestClient(create_app(session_store=store, assets_root=_tmp_root()))
    client.post("/api/web/v1/session/exchange",
                json={"secret": "dashdef-w6-secret"})
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200, login.text
    return client, login.json()["csrf_token"]


def _tmp_root() -> Path:
    import tempfile
    return Path(tempfile.gettempdir())


def _username(user_id: int) -> str:
    import db as _db
    with _db.get_session() as session:
        row = session.query(_db.User).filter(_db.User.id == user_id).first()
        return row.username


@pytest.fixture()
def session():
    init_db()
    user_id = _user("main")
    client, csrf = _client_for(user_id, _username(user_id))
    try:
        yield client, csrf
    finally:
        client.close()
        delete_user_account(user_id)


def _post(client: TestClient, csrf: str, body: dict):
    return client.post(_DASHBOARDS, json=body, headers={"X-CSRF-Token": csrf})


def _assert_rejected(client: TestClient, csrf: str, definition, *, label="",
                     msg=None, loc=_LOC, definition_version=None):
    body = {"name": f"V {label}".strip(),
            "definition_json": definition}
    if definition_version is not None:
        body["definition_version"] = definition_version
    response = _post(client, csrf, body)
    assert response.status_code == 422, (label, response.status_code)
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR", label
    assert error["message"] == "Request validation failed", label
    detail = error["details"][0]
    assert detail["loc"] == loc, (label, detail)
    if msg is not None:
        assert detail["msg"] == msg, (label, detail["msg"])
    return detail


# ── Top-level definition shape ────────────────────────────────────────────────

def test_definition_rejections_object_version_panels(session):
    client, csrf = session
    _assert_rejected(client, csrf, [1, 2], label="not-object",
                     msg="Input should be a valid dictionary",
                     loc=_LOC, definition_version=None)
    # The non-dict case never reaches the domain validator (pydantic type
    # check), so loc/msg differ; every domain case shares the prefix below.
    _assert_rejected(client, csrf, _defn(bogus=1), label="unknown-top",
                     msg="Value error, dashboard definition contains unknown fields")
    _assert_rejected(client, csrf, _defn(schema_version=2), label="version-2",
                     msg="Value error, unsupported dashboard schema version")
    _assert_rejected(client, csrf, {"panels": []}, label="version-missing",
                     msg="Value error, unsupported dashboard schema version")
    _assert_rejected(client, csrf, _defn(schema_version=True), label="version-bool",
                     msg="Value error, unsupported dashboard schema version")
    _assert_rejected(client, csrf, {"schema_version": 1}, label="panels-missing",
                     msg="Value error, dashboard definitions support at most 24 panels")
    _assert_rejected(client, csrf, _defn(panels={}), label="panels-not-list",
                     msg="Value error, dashboard definitions support at most 24 panels")
    _assert_rejected(client, csrf,
                     _defn(panels=[_panel() for _ in range(25)]),
                     label="25-panels",
                     msg="Value error, dashboard definitions support at most 24 panels")


def test_definition_rejections_panel_shape(session):
    client, csrf = session
    _assert_rejected(client, csrf, _defn(panels=["x"]), label="panel-not-object",
                     msg="Value error, panel 1 must be an object")
    _assert_rejected(client, csrf, _defn(panels=[_panel(extra=1)]),
                     label="panel-unknown-field",
                     msg="Value error, panel 1 contains unknown fields")
    _assert_rejected(client, csrf,
                     _defn(panels=[{"id": str(uuid.uuid4()), "title": "t"}]),
                     label="panel-missing-required",
                     msg="Value error, panel 1 is missing required fields")
    _assert_rejected(client, csrf, _defn(panels=[_panel(id="not-a-uuid")]),
                     label="panel-id-not-uuid",
                     msg="Value error, panel 1 id must be a UUID")
    shared = str(uuid.uuid4())
    _assert_rejected(client, csrf,
                     _defn(panels=[_panel(id=shared), _panel(id=shared)]),
                     label="duplicate-panel-ids",
                     msg="Value error, panel IDs must be unique")
    _assert_rejected(client, csrf, _defn(panels=[_panel(title="   ")]),
                     label="blank-title",
                     msg="Value error, panel 1 title must not be blank")
    _assert_rejected(client, csrf, _defn(panels=[_panel(title="x" * 121)]),
                     label="long-title",
                     msg="Value error, panel 1 title must be 1..120 characters of text")
    _assert_rejected(client, csrf, _defn(panels=[_panel(visualization="Radar")]),
                     label="unknown-visualization",
                     msg="Value error, panel 1 visualization is not allowed")
    _assert_rejected(client, csrf, _defn(panels=[_panel(format="HEX")]),
                     label="unknown-format",
                     msg="Value error, panel 1 format is not allowed")


def test_definition_rejections_query_shape(session):
    client, csrf = session

    def panel_query(**query):
        return _defn(panels=[_panel(query=query)])

    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total", bogus=1),
                     label="query-unknown-field",
                     msg="Value error, query contains unknown fields")
    _assert_rejected(client, csrf,
                     panel_query(dataset="ORDERS", metric="expense.total"),
                     label="unknown-dataset",
                     msg="Value error, query dataset is not allowed")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="income.total"),
                     label="bad-metric",
                     msg="Value error, query metric is not allowed for dataset")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric=7),
                     label="metric-not-string",
                     msg="Value error, query metric is not allowed for dataset")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 dimensions=["month", "category", "merchant"]),
                     label="three-dimensions",
                     msg="Value error, query supports at most two dimensions")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 dimensions=["source"]),
                     label="dimension-not-allowed",
                     msg="Value error, query dimension is not allowed for dataset")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 dimensions=["month", "month"]),
                     label="duplicate-dimensions",
                     msg="Value error, query dimensions must be unique")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 comparison="SAME_PERIOD"),
                     label="comparison-bad",
                     msg="Value error, query comparison is not allowed")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 limit=0),
                     label="limit-0", msg="Value error, query limit must be 1..500")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 limit=501),
                     label="limit-501", msg="Value error, query limit must be 1..500")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 limit=True),
                     label="limit-bool", msg="Value error, query limit must be 1..500")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 sort=[{"field": "bogus", "direction": "ascending"}]),
                     label="sort-bad-field", msg="Value error, sort field is not allowed")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 sort=[{"field": "category", "direction": "up"}]),
                     label="sort-bad-direction",
                     msg="Value error, sort direction is not allowed")
    _assert_rejected(client, csrf,
                     panel_query(dataset="EXPENSES", metric="expense.total",
                                 dimensions=["month"],
                                 sort=[{"field": "month", "direction": "ascending"},
                                       {"field": "expense.total", "direction": "descending"},
                                       {"field": "category", "direction": "ascending"}]),
                     label="three-sorts", msg="Value error, query has too many sort fields")


def test_definition_rejections_filters(session):
    client, csrf = session

    def with_filters(filters):
        return _defn(panels=[_panel(query={
            "dataset": "EXPENSES", "metric": "expense.total",
            "filters": filters})])

    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "equals",
                                    "value": "Food", "extra": 1}]),
                     label="filter-unknown-fields",
                     msg="Value error, query filter has unknown or missing fields")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "color", "operator": "equals",
                                    "value": "red"}]),
                     label="filter-bad-field",
                     msg="Value error, query filter field is not allowed")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "contains",
                                    "value": "Food"}]),
                     label="filter-bad-operator",
                     msg="Value error, query filter operator is not allowed")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "in",
                                    "value": []}]),
                     label="filter-in-empty",
                     msg="Value error, query filter in values are bounded and non-empty")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "in",
                                    "value": [f"c{i}" for i in range(21)]}]),
                     label="filter-in-21",
                     msg="Value error, query filter in values are bounded and non-empty")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "equals",
                                    "value": "SELECT * FROM expenses"}]),
                     label="filter-sql-value",
                     msg="Value error, dashboard definition contains unsafe text")
    _assert_rejected(client, csrf,
                     with_filters([{"field": "category", "operator": "equals",
                                    "value": "a;b"}]),
                     label="filter-semicolon",
                     msg="Value error, dashboard definition contains unsafe text")


def test_definition_rejections_period(session):
    client, csrf = session
    _assert_rejected(client, csrf, _defn(period={"mode": "WEEK"}),
                     label="period-bad-mode",
                     msg="Value error, period mode is not allowed")
    _assert_rejected(client, csrf, _defn(period={"mode": "CUSTOM"}),
                     label="period-custom-no-dates",
                     msg="Value error, custom period requires start and end")
    _assert_rejected(client, csrf,
                     _defn(period={"mode": "CUSTOM", "start": "2026-03-01",
                                   "end": "2026-01-01"}),
                     label="period-end-before-start",
                     msg="Value error, period end must be after start")
    _assert_rejected(client, csrf,
                     _defn(period={"mode": "CURRENT", "start": "2026-01-01"}),
                     label="period-noncustom-dates",
                     msg="Value error, only custom periods may contain dates")
    _assert_rejected(client, csrf,
                     _defn(period={"mode": "CURRENT", "bogus": 1}),
                     label="period-unknown-field",
                     msg="Value error, period contains unknown fields")


def test_definition_rejections_layouts(session):
    client, csrf = session
    panel = _panel()
    _assert_rejected(client, csrf, _defn(panels=[panel], layouts={"watch": []}),
                     label="layout-bad-breakpoint",
                     msg="Value error, layout breakpoint is not allowed")
    _assert_rejected(client, csrf,
                     _defn(panels=[panel], layouts={"desktop": [
                         {"i": str(uuid.uuid4()), "x": 0, "y": 0, "w": 4, "h": 2}]}),
                     label="layout-unknown-panel",
                     msg="Value error, layout references an unknown or duplicate panel")
    _assert_rejected(client, csrf,
                     _defn(panels=[panel], layouts={"desktop": [
                         {"i": panel["id"], "x": 10, "y": 0, "w": 4, "h": 2}]}),
                     label="layout-width-overflow",
                     msg="Value error, layout item exceeds the grid width")
    _assert_rejected(client, csrf,
                     _defn(panels=[panel], layouts={"desktop": [
                         {"i": panel["id"], "x": -1, "y": 0, "w": 4, "h": 2}]}),
                     label="layout-negative-x",
                     msg="Value error, layout position is out of bounds")
    _assert_rejected(client, csrf,
                     _defn(panels=[panel], layouts={"desktop": [
                         {"i": panel["id"], "id": panel["id"],
                          "x": 0, "y": 0, "w": 4, "h": 2}]}),
                     label="layout-id-key-dup",
                     msg="Value error, desktop layout item has unknown or missing fields")


def test_definition_rejections_unsafe_content_and_bounds(session):
    client, csrf = session
    _assert_rejected(client, csrf, _defn(metadata={"sql": "drop table users"}),
                     label="unsafe-key",
                     msg="Value error, dashboard definition contains executable fields")
    _assert_rejected(client, csrf,
                     _defn(metadata={"note": "<script>alert(1)</script>"}),
                     label="unsafe-text",
                     msg="Value error, dashboard definition contains unsafe text")
    nested = 1
    for key in "abcdefgh":                     # depth 10 > MAX_DEFINITION_DEPTH
        nested = {key: nested}
    _assert_rejected(client, csrf, _defn(metadata=nested), label="too-deep",
                     msg="Value error, dashboard definition is too deeply nested")
    _assert_rejected(client, csrf, _defn(metadata={"note": "x" * 257}),
                     label="string-too-long",
                     msg="Value error, dashboard definition contains unsafe text")
    _assert_rejected(client, csrf,
                     _defn(metadata={"blob": ["x" * 200] * 400}),  # ~80KB > 64KB
                     label="definition-too-large",
                     msg="Value error, dashboard definition is too large")
    _assert_rejected(client, csrf,
                     _defn(panels=[_panel(
                         filters=[{"field": "category", "operator": "equals",
                                   "value": "Food"}],
                         filter_overrides=[
                             {"field": "category", "operator": "equals",
                              "value": "Bar"}])]),
                     label="filters-and-overrides",
                     msg="Value error, panel 1 cannot define both filters and filter_overrides")


def test_definition_rejects_non_finite_json_numbers(session):
    """Auditor B finding re-pinned: NaN/Infinity pass the wire as JSON
    literals and must be rejected with the non-finite message."""
    client, csrf = session
    for label, literal in (("NaN", "NaN"), ("Infinity", "Infinity")):
        definition = {"schema_version": 1, "panels": [],
                      "metadata": {"score": f"__{label}__"}}
        payload = json.dumps({"name": f"V {label}", "definition_json": definition}
                             ).replace(f'"__{label}__"', literal)
        response = client.post(_DASHBOARDS, content=payload.encode(),
                               headers={"X-CSRF-Token": csrf,
                                        "Content-Type": "application/json"})
        assert response.status_code == 422, label
        detail = response.json()["error"]["details"][0]
        assert detail["loc"] == _LOC, label
        assert detail["msg"] == \
            "Value error, dashboard definition contains a non-finite number", label


# ── Canonicalization on accept ────────────────────────────────────────────────

def test_valid_definition_is_canonicalized_on_accept(session):
    client, csrf = session
    panel = _panel(visualization="stacked bar", format="currency",
                   query={"dataset": "EXPENSES", "metric": "expense.total",
                          "dimensions": ["month"],
                          "filters": [{"field": "category", "operator": "in",
                                       "value": ["Food", "Bars"]}],
                          "period": {"mode": "CUSTOM",
                                     "start": "2026-01-01", "end": "2026-03-01"},
                          "comparison": "PREVIOUS_PERIOD",
                          "sort": [{"field": "month",
                                    "direction": "descending"}],
                          "limit": 10})
    response = _post(client, csrf, {
        "name": "Canon",
        "definition_json": {
            "schema_version": 1,
            "period": {"mode": "DASHBOARD"},
            "filters": [{"field": "currency", "operator": "equals",
                         "value": "EUR"}],
            "panels": [panel],
            "layouts": {"desktop": [{"i": panel["id"], "x": 0, "y": 0,
                                     "w": 12, "h": 3}],
                        "tablet": [], "mobile": []},
            "metadata": {"origin": "probe"},
        }})
    assert response.status_code == 201, response.text
    assert response.json()["definition_json"] == {
        "schema_version": 1,
        "period": {"mode": "DASHBOARD"},
        "filters": [{"field": "currency", "operator": "equals",
                     "value": "EUR"}],
        "panels": [{
            "id": panel["id"],
            "title": "P",
            "visualization": "Stacked bar",       # alias canonicalized
            "format": "CURRENCY",                 # lowercase alias uppercased
            "query": {
                "dataset": "EXPENSES",
                "metric": "expense.total",
                "dimensions": ["month"],
                "filters": [{"field": "category", "operator": "in",
                             "value": ["Food", "Bars"]}],
                "period": {"mode": "CUSTOM", "start": "2026-01-01",
                           "end": "2026-03-01"},
                "comparison": "PREVIOUS_PERIOD",
                "sort": [{"field": "month", "direction": "descending"}],
                "limit": 10,
            },
        }],
        "layouts": {"desktop": [{"i": panel["id"], "x": 0, "y": 0,
                                 "w": 12, "h": 3}],
                    "tablet": [], "mobile": []},
        "metadata": {"origin": "probe"},
    }


def test_visualization_and_format_aliases_are_accepted(session):
    client, csrf = session
    for index, (raw, canonical) in enumerate((
            ("KPI", "KPI"), ("kpi", "KPI"), ("line", "Line"),
            ("Stacked bar", "Stacked bar"), ("stacked-bar", "Stacked bar"),
            ("stacked_bar", "Stacked bar"), ("Table", "Table"),
            ("TABLE", "Table"), ("donut", "Donut"), ("AREA", "Area"))):
        response = _post(client, csrf, {
            "name": f"viz {index}", "definition_json": _defn(
                panels=[_panel(visualization=raw)])})
        assert response.status_code == 201, raw
        assert response.json()["definition_json"]["panels"][0][
            "visualization"] == canonical, raw
    response = _post(client, csrf, {
        "name": "fmt", "definition_json": _defn(
            panels=[_panel(format="compact")])})
    assert response.json()["definition_json"]["panels"][0]["format"] == "COMPACT"


def test_uuid_panel_ids_are_normalized(session):
    client, csrf = session
    raw = str(uuid.uuid4()).upper()
    response = _post(client, csrf, {
        "name": "uuid norm",
        "definition_json": _defn(panels=[_panel(id=raw)])})
    assert response.status_code == 201
    assert response.json()["definition_json"]["panels"][0]["id"] == raw.lower()


def test_comparison_and_sort_direction_are_case_sensitive(session):
    client, csrf = session
    # Unlike visualization/format, these are exact-match enums with no alias
    # normalization — the canonicalization probe proved lowercase forms fail.
    _assert_rejected(client, csrf,
                     _defn(panels=[_panel(query={
                         "dataset": "EXPENSES", "metric": "expense.total",
                         "comparison": "previous_period"})]),
                     label="comparison-lower",
                     msg="Value error, query comparison is not allowed")
    _assert_rejected(client, csrf,
                     _defn(panels=[_panel(query={
                         "dataset": "EXPENSES", "metric": "expense.total",
                         "sort": [{"field": "month",
                                   "direction": "DESCENDING"}]})]),
                     label="direction-upper",
                     msg="Value error, sort direction is not allowed")


# ── Body-level field pins (name / definition_version / scope) ────────────────

def test_definition_version_bounds_and_whole_number_rule(session):
    client, csrf = session
    response = _post(client, csrf, {"name": "v0",
                                    "definition_json": _defn(),
                                    "definition_version": 0})
    detail = response.json()["error"]["details"][0]
    assert response.status_code == 422
    assert detail["loc"] == ["body", "definition_version"]
    assert detail["type"] == "greater_than_equal"
    assert detail["msg"] == "Input should be greater than or equal to 1"

    response = _post(client, csrf, {"name": "v101",
                                    "definition_json": _defn(),
                                    "definition_version": 101})
    detail = response.json()["error"]["details"][0]
    assert response.status_code == 422
    assert detail["loc"] == ["body", "definition_version"]
    assert detail["type"] == "less_than_equal"
    assert detail["msg"] == "Input should be less than or equal to 100"

    for bad in (True, "1", 1.5):
        response = _post(client, csrf, {"name": "vbool",
                                        "definition_json": _defn(),
                                        "definition_version": bad})
        assert response.status_code == 422, bad
        detail = response.json()["error"]["details"][0]
        assert detail["loc"] == ["body", "definition_version"], bad
        assert detail["type"] == "value_error", bad
        assert detail["msg"] == \
            "Value error, definition_version must be a whole number", bad

    boundary = _post(client, csrf, {"name": "v100",
                                    "definition_json": _defn(),
                                    "definition_version": 100})
    assert boundary.status_code == 201
    assert boundary.json()["definition_version"] == 100


def test_name_and_scope_field_pins(session):
    client, csrf = session
    response = _post(client, csrf, {"name": "   ", "definition_json": _defn()})
    detail = response.json()["error"]["details"][0]
    assert response.status_code == 422
    assert detail["loc"] == ["body", "name"]
    assert detail["type"] == "value_error"
    assert detail["msg"] == "Value error, name must not be blank"

    response = _post(client, csrf, {"name": "x" * 121,
                                    "definition_json": _defn()})
    detail = response.json()["error"]["details"][0]
    assert response.status_code == 422
    assert detail["loc"] == ["body", "name"]
    assert detail["type"] == "string_too_long"
    assert detail["msg"] == "String should have at most 120 characters"

    response = _post(client, csrf, {"name": "Team scope",
                                    "scope": "TEAM",
                                    "definition_json": _defn()})
    detail = response.json()["error"]["details"][0]
    assert response.status_code == 422
    assert detail["loc"] == ["body", "scope"]
    assert detail["type"] == "literal_error"
    assert detail["msg"] == "Input should be 'PERSONAL' or 'HOUSEHOLD'"
