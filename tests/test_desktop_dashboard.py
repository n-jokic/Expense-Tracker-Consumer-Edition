"""Desktop dashboard CRUD surface — Wave-6 characterization regeneration.

The original tests/test_desktop_dashboard.py was destroyed in the 2026-09-07
incident and was never recoverable. This file re-pins the EXISTING surface
(server/desktop/dashboard_api.py + services/dashboard_commands.py) as it
behaves TODAY; every expectation below was derived from live probes of the
real app, not from the lost file. No production code was touched.

Scope (deliberately complementary to the surviving tests/):
* tests/test_desktop_dashboard_api.py already pins the service-owned-write
  law, the ordered If-Match ladder against a live row, tombstone audits,
  default-pin demotion, limit/name/scope rejections and the Idempotency-Key
  lifecycle — none of that is duplicated here.
* tests/test_desktop_dashboard_data.py owns the data/preview engine.
* THIS file pins the remaining lost breadth: record/list wire shapes (closed
  key sets), list ordering, auth (401) / CSRF (403) / wrong-method (405)
  envelopes, delete + no-key replay, two-user ownership isolation over HTTP,
  and household-shared visibility via _visible_query (members read, only the
  owner mutates).

Timestamp wire shape (#57, normalized): created_at and updated_at
serialize in the SAME naive-UTC ISO shape (no "Z") on EVERY response —
create, list, GET and PATCH alike. The desktop API's majority convention
is the naive SQLite round-trip shape (travel geocoded_at is exact-pinned
naive in tests/test_desktop_travel.py; rewards earned_at, audit-log
timestamps and settings rates_updated_at all round-trip naive too), so
the response model reduces fresh aware-UTC stamps (create/PATCH) to that
shape instead of re-applying offsets after reloads.
"""

import uuid
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from auth import hash_password
from db import create_user, delete_user_account, get_user_by_username, init_db
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

_DASHBOARDS = "/api/web/v1/dashboards"
_CATALOG = "/api/web/v1/dashboard-catalog"
_UNAUTH = {"error": {"code": "UNAUTHENTICATED",
                     "message": "Authentication required", "details": None}}
_CSRF_INVALID = {"error": {"code": "CSRF_INVALID",
                           "message": "CSRF token is missing or invalid",
                           "details": None}}
_METHOD_405 = {"error": {"code": "METHOD_NOT_ALLOWED",
                         "message": "Method not allowed", "details": None}}
_NOT_FOUND = {"error": {"code": "DASHBOARD_NOT_FOUND",
                        "message": "Dashboard not found", "details": None}}
_RECORD_KEYS = {"id", "user_id", "name", "scope", "household_id",
                "definition_json", "definition_version", "revision",
                "is_default", "created_at", "updated_at"}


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


_username_of: dict[str, str] = {}


def _user(tag: str) -> int:
    username = f"dash_w6_{tag}_{uuid.uuid4().hex[:10]}"
    user_id = create_user(username, f"{username}@example.test",
                          hash_password("password123"), f"Dash {tag}")
    _username_of[tag] = username
    return user_id


def _client(tag: str) -> tuple[TestClient, str, int]:
    """Real desktop app + real session exchange/login (mirrors
    tests/test_desktop_dashboard_api.py's bootstrap)."""
    username = _username_of[tag]
    store = DesktopSessionStore(startup_secret="dash-w6-secret")
    client = TestClient(create_app(session_store=store, assets_root=_tmp_root()))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "dash-w6-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200, login.text
    return client, login.json()["csrf_token"], get_user_by_username(username)["id"]


def _tmp_root() -> Path:
    import tempfile
    return Path(tempfile.gettempdir())


def _create(client: TestClient, csrf: str, name="Board", **over):
    body = {"name": name, "scope": over.pop("scope", "PERSONAL"),
            "definition_json": over.pop("definition_json", _defn())}
    body.update(over)
    return client.post(_DASHBOARDS, json=body, headers={"X-CSRF-Token": csrf})


# ── Auth / CSRF / wrong-method envelopes ──────────────────────────────────────

def test_unauthenticated_reads_answer_the_exact_401_envelope(tmp_path: Path):
    init_db()
    store = DesktopSessionStore(startup_secret="dash-w6-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    client.post("/api/web/v1/session/exchange", json={"secret": "dash-w6-secret"})
    try:
        for method, path in (("GET", _DASHBOARDS), ("GET", _CATALOG),
                             ("GET", f"{_DASHBOARDS}/{uuid.uuid4()}")):
            response = getattr(client, method.lower())(path)
            assert response.status_code == 401, path
            assert response.json() == _UNAUTH, path
    finally:
        client.close()


def test_mutations_without_or_with_wrong_csrf_get_the_403_envelope(tmp_path: Path):
    init_db()
    user_id = _user("csrf")
    try:
        client, csrf, _ = _client("csrf")
        try:
            body = {"name": "No CSRF", "definition_json": _defn()}
            missing = client.post(_DASHBOARDS, json=body)
            assert missing.status_code == 403
            assert missing.json() == _CSRF_INVALID
            wrong = client.post(_DASHBOARDS, json=body,
                                headers={"X-CSRF-Token": "not-the-token"})
            assert wrong.status_code == 403
            assert wrong.json() == _CSRF_INVALID
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_wrong_methods_get_the_405_envelope(tmp_path: Path):
    init_db()
    user_id = _user("m405")
    try:
        client, csrf, _ = _client("m405")
        try:
            put = client.put(f"{_DASHBOARDS}/{uuid.uuid4()}", json={},
                             headers={"X-CSRF-Token": csrf})
            assert put.status_code == 405
            assert put.json() == _METHOD_405
            post_catalog = client.post(_CATALOG, json={},
                                       headers={"X-CSRF-Token": csrf})
            assert post_catalog.status_code == 405
            assert post_catalog.json() == _METHOD_405
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


# ── Create / read wire shapes ─────────────────────────────────────────────────

def test_create_returns_the_canonical_record_with_a_closed_key_set(tmp_path: Path):
    init_db()
    user_id = _user("create")
    try:
        client, csrf, _ = _client("create")
        try:
            panel = _panel()
            created = _create(client, csrf, name="  Padded name  ",
                              definition_json=_defn(panels=[panel]),
                              definition_version=2)
            assert created.status_code == 201
            body = created.json()
            assert set(body) == _RECORD_KEYS
            uuid.UUID(body["id"])
            assert body["user_id"] == user_id
            assert body["name"] == "Padded name"          # stripped, not raw
            assert body["scope"] == "PERSONAL"
            assert body["household_id"] is None
            assert body["definition_version"] == 2
            assert body["revision"] == 1
            assert body["is_default"] is False
            # #57: naive-UTC ISO, no "Z" — the same shape every other
            # response (GET/list/PATCH) serves for these fields.
            for stamp in (body["created_at"], body["updated_at"]):
                assert not stamp.endswith("Z"), stamp
                assert datetime.fromisoformat(stamp).tzinfo is None, stamp
            assert body["definition_json"] == {
                "schema_version": 1,
                "panels": [{**panel, "query": {
                    "dataset": "EXPENSES", "metric": "expense.total",
                    "dimensions": [], "filters": [],
                    "period": {"mode": "DASHBOARD"}, "comparison": "NONE",
                    "sort": [], "limit": 100}}],
            }
            # defaults when omitted: definition_version 1
            default = _create(client, csrf, name="Defaults board")
            assert default.status_code == 201
            assert default.json()["definition_version"] == 1
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_get_one_echoes_the_record_and_missing_ids_404(tmp_path: Path):
    init_db()
    user_id = _user("get")
    try:
        client, csrf, _ = _client("get")
        try:
            created = _create(client, csrf, name="Gettable").json()
            got = client.get(f"{_DASHBOARDS}/{created['id']}")
            assert got.status_code == 200
            body = got.json()
            assert set(body) == _RECORD_KEYS
            assert body["id"] == created["id"]
            assert body["name"] == "Gettable"
            assert body["revision"] == 1
            assert body["definition_json"] == created["definition_json"]
            missing = client.get(f"{_DASHBOARDS}/{uuid.uuid4()}")
            assert missing.status_code == 404
            assert missing.json() == _NOT_FOUND
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_list_orders_default_first_then_case_sensitive_name(tmp_path: Path):
    init_db()
    user_id = _user("order")
    try:
        client, csrf, _ = _client("order")
        try:
            _create(client, csrf, name="b board")
            _create(client, csrf, name="a board")
            _create(client, csrf, name="zeta", is_default=True)
            names = [row["name"] for row in
                     client.get(_DASHBOARDS).json()]
            # is_default DESC first, then name ASC in SQL byte order
            # (uppercase before lowercase, no case-folding).
            assert names == ["zeta", "a board", "b board"]
            defaults = [row["is_default"] for row in
                        client.get(_DASHBOARDS).json()]
            assert defaults == [True, False, False]
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_cross_user_name_reuse_is_allowed_uniqueness_is_per_owner(tmp_path: Path):
    init_db()
    user_a, user_b = _user("name-a"), _user("name-b")
    try:
        client_a, csrf_a, _ = _client("name-a")
        client_b, csrf_b, _ = _client("name-b")
        try:
            first = _create(client_a, csrf_a, name="Common")
            second = _create(client_b, csrf_b, name="Common")
            assert first.status_code == 201
            assert second.status_code == 201
        finally:
            client_a.close()
            client_b.close()
    finally:
        delete_user_account(user_a)
        delete_user_account(user_b)


# ── PATCH / DELETE envelopes (only shapes not pinned in *_dashboard_api) ──────

def test_patch_success_advances_revision_and_keeps_created_at_instant(tmp_path: Path):
    init_db()
    user_id = _user("patch")
    try:
        client, csrf, _ = _client("patch")
        try:
            created = _create(client, csrf, name="Before").json()
            patched = client.patch(f"{_DASHBOARDS}/{created['id']}",
                                   json={"name": "After"},
                                   headers={"X-CSRF-Token": csrf,
                                            "If-Match": "1"})
            assert patched.status_code == 200
            body = patched.json()
            assert body["name"] == "After"
            assert body["revision"] == 2
            assert body["definition_json"] == created["definition_json"]
            # #57 normalization: create, PATCH and GET all return the SAME
            # naive-UTC wire shape — created_at is the identical string on
            # all three responses (same instant, no "Z"-suffix flipping).
            assert body["created_at"] == created["created_at"]
            assert not body["created_at"].endswith("Z")
            assert datetime.fromisoformat(body["created_at"]).tzinfo is None
            assert body["updated_at"] >= body["created_at"]   # moved forward
            assert not body["updated_at"].endswith("Z")
            fetched = client.get(f"{_DASHBOARDS}/{created['id']}").json()
            assert fetched["created_at"] == created["created_at"]
            assert fetched["updated_at"] == body["updated_at"]
            # Quoted If-Match values are accepted (quotes stripped).
            quoted = client.patch(f"{_DASHBOARDS}/{created['id']}",
                                  json={"name": "Quoted"},
                                  headers={"X-CSRF-Token": csrf,
                                           'If-Match': '"2"'})
            assert quoted.status_code == 200
            assert quoted.json()["revision"] == 3
            assert quoted.json()["name"] == "Quoted"
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_patch_rejects_explicit_nulls_and_unknown_fields(tmp_path: Path):
    init_db()
    user_id = _user("patch422")
    try:
        client, csrf, _ = _client("patch422")
        try:
            created = _create(client, csrf, name="Guard").json()
            headers = {"X-CSRF-Token": csrf, "If-Match": "1"}
            null = client.patch(f"{_DASHBOARDS}/{created['id']}",
                                json={"name": None}, headers=headers)
            assert null.status_code == 422
            detail = null.json()["error"]["details"][0]
            assert detail["loc"] == ["body"]
            assert detail["type"] == "value_error"
            assert detail["msg"] == \
                "Value error, dashboard patch fields cannot be null"
            unknown = client.patch(f"{_DASHBOARDS}/{created['id']}",
                                   json={"bogus": 1}, headers=headers)
            assert unknown.status_code == 422
            detail = unknown.json()["error"]["details"][0]
            assert detail["loc"] == ["body", "bogus"]
            assert detail["type"] == "extra_forbidden"
            assert detail["msg"] == "Extra inputs are not permitted"
            # Neither rejection consumed the revision.
            still = client.get(f"{_DASHBOARDS}/{created['id']}").json()
            assert still["revision"] == 1
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


def test_delete_tombstones_then_replays_404_without_a_key(tmp_path: Path):
    init_db()
    user_id = _user("delete")
    try:
        client, csrf, _ = _client("delete")
        try:
            created = _create(client, csrf, name="Doomed").json()
            deleted = client.delete(f"{_DASHBOARDS}/{created['id']}",
                                    headers={"X-CSRF-Token": csrf,
                                             "If-Match": "1"})
            assert deleted.status_code == 200
            assert deleted.json() == {"deleted": True, "revision": 2}
            replay_get = client.get(f"{_DASHBOARDS}/{created['id']}")
            assert replay_get.status_code == 404
            assert replay_get.json() == _NOT_FOUND
            # No-key replay of the committed delete is a plain 404 (the
            # Idempotency-Key tombstone replay lives in *_dashboard_api).
            replay_delete = client.delete(f"{_DASHBOARDS}/{created['id']}",
                                          headers={"X-CSRF-Token": csrf,
                                                   "If-Match": "2"})
            assert replay_delete.status_code == 404
            assert replay_delete.json() == _NOT_FOUND
            assert client.get(_DASHBOARDS).json() == []
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


# ── Ownership scoping over HTTP (two users) ───────────────────────────────────

def test_other_user_sees_nothing_and_mutations_404(tmp_path: Path):
    init_db()
    user_a, user_b = _user("own-a"), _user("own-b")
    try:
        client_a, csrf_a, _ = _client("own-a")
        client_b, csrf_b, _ = _client("own-b")
        try:
            created = _create(client_a, csrf_a, name="A private",
                              definition_json=_defn(panels=[_panel()])).json()
            assert client_b.get(_DASHBOARDS).json() == []
            foreign = f"{_DASHBOARDS}/{created['id']}"
            got = client_b.get(foreign)
            assert got.status_code == 404
            assert got.json() == _NOT_FOUND
            patched = client_b.patch(foreign, json={"name": "Hijack"},
                                     headers={"X-CSRF-Token": csrf_b,
                                              "If-Match": "1"})
            assert patched.status_code == 404
            assert patched.json() == _NOT_FOUND
            deleted = client_b.delete(foreign,
                                      headers={"X-CSRF-Token": csrf_b,
                                               "If-Match": "1"})
            assert deleted.status_code == 404
            assert deleted.json() == _NOT_FOUND
            # The owner's row is untouched by all three attempts.
            assert client_a.get(foreign).json()["name"] == "A private"
        finally:
            client_a.close()
            client_b.close()
    finally:
        delete_user_account(user_a)
        delete_user_account(user_b)


def test_household_board_is_visible_to_members_but_mutable_only_by_owner(tmp_path: Path):
    init_db()
    user_a, user_b, user_c = _user("hh-a"), _user("hh-b"), _user("hh-c")
    try:
        from services import household_commands
        outcome = household_commands.create(user_a, name="Dash HH")
        household_commands.join(user_b, invite_code=outcome.invite_code)
        import db as _db
        household_id = _db.get_household_by_member(user_a)["id"]

        client_a, csrf_a, _ = _client("hh-a")
        client_b, csrf_b, _ = _client("hh-b")
        client_c, _, _ = _client("hh-c")
        try:
            created = _create(client_a, csrf_a, name="Shared board",
                              scope="HOUSEHOLD").json()
            assert created["scope"] == "HOUSEHOLD"
            assert created["household_id"] == household_id
            assert created["user_id"] == user_a        # ownership stays

            # Member B: visible in list + readable, but NOT mutable.
            assert [row["name"] for row in
                    client_b.get(_DASHBOARDS).json()] == ["Shared board"]
            assert client_b.get(
                f"{_DASHBOARDS}/{created['id']}").status_code == 200
            assert client_b.get(
                f"{_DASHBOARDS}/{created['id']}/data").status_code == 200
            member_patch = client_b.patch(
                f"{_DASHBOARDS}/{created['id']}", json={"name": "Member edit"},
                headers={"X-CSRF-Token": csrf_b, "If-Match": "1"})
            assert member_patch.status_code == 404
            assert member_patch.json() == _NOT_FOUND

            # Non-member C: fully invisible.
            assert client_c.get(_DASHBOARDS).json() == []
            outsider = client_c.get(f"{_DASHBOARDS}/{created['id']}")
            assert outsider.status_code == 404
            assert outsider.json() == _NOT_FOUND
        finally:
            client_a.close()
            client_b.close()
            client_c.close()
    finally:
        delete_user_account(user_a)
        delete_user_account(user_b)
        delete_user_account(user_c)


def test_member_created_household_board_is_visible_to_the_owner(tmp_path: Path):
    init_db()
    user_a, user_b = _user("hh2-a"), _user("hh2-b")
    try:
        from services import household_commands
        outcome = household_commands.create(user_a, name="Dash HH 2")
        household_commands.join(user_b, invite_code=outcome.invite_code)

        client_a, csrf_a, _ = _client("hh2-a")
        client_b, csrf_b, _ = _client("hh2-b")
        try:
            created = _create(client_b, csrf_b, name="B shared",
                              scope="HOUSEHOLD").json()
            names = [row["name"] for row in
                     client_a.get(_DASHBOARDS).json()]
            assert names == ["B shared"]
            owner_view = client_a.get(f"{_DASHBOARDS}/{created['id']}")
            assert owner_view.status_code == 200
            assert owner_view.json()["user_id"] == user_b
            assert owner_view.json()["household_id"] == created["household_id"]
        finally:
            client_a.close()
            client_b.close()
    finally:
        delete_user_account(user_a)
        delete_user_account(user_b)


def test_patch_scope_flip_sets_and_clears_household_id(tmp_path: Path):
    init_db()
    user_a, user_b = _user("flip-a"), _user("flip-b")
    try:
        from services import household_commands
        outcome = household_commands.create(user_a, name="Flip HH")
        household_commands.join(user_b, invite_code=outcome.invite_code)
        import db as _db
        household_id = _db.get_household_by_member(user_a)["id"]

        client_a, csrf_a, _ = _client("flip-a")
        try:
            created = _create(client_a, csrf_a, name="Flipper").json()
            headers = {"X-CSRF-Token": csrf_a, "If-Match": "1"}
            shared = client_a.patch(f"{_DASHBOARDS}/{created['id']}",
                                    json={"scope": "HOUSEHOLD"},
                                    headers=headers)
            assert shared.status_code == 200
            assert shared.json()["scope"] == "HOUSEHOLD"
            assert shared.json()["household_id"] == household_id
            assert shared.json()["revision"] == 2

            back = client_a.patch(f"{_DASHBOARDS}/{created['id']}",
                                  json={"scope": "PERSONAL"},
                                  headers={"X-CSRF-Token": csrf_a,
                                           "If-Match": "2"})
            assert back.status_code == 200
            assert back.json()["scope"] == "PERSONAL"
            assert back.json()["household_id"] is None
            assert back.json()["revision"] == 3
        finally:
            client_a.close()
    finally:
        delete_user_account(user_a)
        delete_user_account(user_b)


def test_patch_to_household_without_membership_is_scope_invalid(tmp_path: Path):
    init_db()
    user_id = _user("orphan")
    try:
        client, csrf, _ = _client("orphan")
        try:
            created = _create(client, csrf, name="Loner").json()
            patched = client.patch(f"{_DASHBOARDS}/{created['id']}",
                                   json={"scope": "HOUSEHOLD"},
                                   headers={"X-CSRF-Token": csrf,
                                            "If-Match": "1"})
            assert patched.status_code == 400
            error = patched.json()["error"]
            assert error["code"] == "DASHBOARD_SCOPE_INVALID"
            assert error["message"] == \
                "household dashboard requires household membership"
            assert error["details"] is None
            assert client.get(f"{_DASHBOARDS}/{created['id']}").json()[
                "scope"] == "PERSONAL"
        finally:
            client.close()
    finally:
        delete_user_account(user_id)


# ── Catalog (shape not pinned elsewhere) ──────────────────────────────────────

def test_catalog_exposes_the_frozen_semantic_catalog(tmp_path: Path):
    init_db()
    user_id = _user("catalog")
    try:
        client, csrf, _ = _client("catalog")
        try:
            response = client.get(_CATALOG)
            assert response.status_code == 200
            catalog = response.json()
            assert set(catalog) == {"datasets", "metrics", "dimensions"}
            assert set(catalog["datasets"]) == {
                "EXPENSES", "INCOME", "CASH_FLOW", "BUDGETS", "SAVINGS",
                "DEBT", "WEALTH", "TRAVEL", "RECURRING"}
            assert catalog["datasets"]["EXPENSES"] == {
                "metrics": ["expense.total", "expense.count",
                            "expense.average", "expense.change",
                            "expense.share"],
                "dimensions": ["month", "quarter", "year", "category",
                               "merchant", "currency", "account", "trip",
                               "member"],
                "filters": ["month", "category", "merchant", "currency",
                            "account_id", "trip_id", "member_id"],
            }
            assert len(catalog["metrics"]) == 34
            assert all(metadata == {"type": "number"}
                       for metadata in catalog["metrics"].values())
            assert len(catalog["dimensions"]) == 14
            assert all(metadata == {"type": "category"}
                       for metadata in catalog["dimensions"].values())
        finally:
            client.close()
    finally:
        delete_user_account(user_id)
