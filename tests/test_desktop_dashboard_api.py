from pathlib import Path
import json
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from db import AuditLog, create_user, delete_user_account, get_session, init_db
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore


def _client(tmp_path: Path):
    init_db()
    username = f"desktop_board_{uuid.uuid4().hex[:10]}"
    user_id = create_user(username, f"{username}@example.test",
                         hash_password("password123"), "Board User")
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], user_id


def test_dashboard_crud_requires_csrf_and_revision(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        body = {
            "name": "Monthly board", "scope": "PERSONAL",
            "definition_json": {"schema_version": 1, "panels": []},
        }
        denied = client.post("/api/web/v1/dashboards", json=body)
        assert denied.status_code == 403
        created = client.post("/api/web/v1/dashboards", json=body,
                              headers={"X-CSRF-Token": csrf})
        assert created.status_code == 201
        dashboard = created.json()
        assert dashboard["revision"] == 1

        stale = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                             json={"name": "Stale"},
                             headers={"X-CSRF-Token": csrf, "If-Match": "0"})
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "DASHBOARD_REVISION_CONFLICT"

        updated = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                               json={"name": "Updated"},
                               headers={"X-CSRF-Token": csrf, "If-Match": "1"})
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        deleted = client.delete(f"/api/web/v1/dashboards/{dashboard['id']}",
                                headers={"X-CSRF-Token": csrf, "If-Match": "2"})
        assert deleted.status_code == 200 and deleted.json()["revision"] == 3
        assert client.get("/api/web/v1/dashboards").json() == []
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_catalog_and_definition_validation(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        catalog = client.get("/api/web/v1/dashboard-catalog")
        assert catalog.status_code == 200
        assert "EXPENSES" in catalog.json()["datasets"]
        bad = client.post("/api/web/v1/dashboards", json={
            "name": "Unsafe", "definition_json": {
                "schema_version": 1, "panels": [{
                    "id": str(uuid.uuid4()), "title": "Unsafe",
                    "visualization": "Table", "format": "AUTO",
                    "query": {"dataset": "EXPENSES", "metric": "expense.total",
                              "filters": [{"field": "category", "operator": "equals",
                                           "value": "SELECT * FROM expenses"}]},
                }],
            },
        }, headers={"X-CSRF-Token": csrf})
        assert bad.status_code == 422
        null_patch = client.patch("/api/web/v1/dashboards/missing", json={"name": None},
                                  headers={"X-CSRF-Token": csrf, "If-Match": "1"})
        assert null_patch.status_code == 422
    finally:
        client.close()
        delete_user_account(user_id)


# ── Service-owned writes law (W2/#1) ─────────────────────────────────────────
#
# server/desktop handlers must never write through the session: every
# dashboard mutation goes through services/dashboard_commands.py, one
# transaction per command, with audit + dashboard-revision semantics.


def test_desktop_handlers_route_no_direct_session_writes():
    desktop_dir = Path(__file__).resolve().parents[1] / "server" / "desktop"
    forbidden = (
        re.compile(r"\bsession\s*\.\s*(?:add|delete|flush|merge)\s*\("),
        re.compile(r"\bsetattr\s*\("),
        re.compile(r"\bdashboard\.[A-Za-z_]+\s*=[^=]"),
    )
    offenders = []
    for path in sorted(desktop_dir.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for pattern in forbidden:
            for match in pattern.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                offenders.append(f"{path.name}:{line}: {match.group(0)!r}")
    assert offenders == [], (
        "server/desktop must not mutate rows directly; route all writes "
        "through the owning service: " + "; ".join(offenders))


def _dashboard_audits(user_id: int, record_id: str) -> list[tuple[str, dict]]:
    with get_session() as session:
        rows = (session.query(AuditLog)
                .filter(AuditLog.user_id == user_id,
                        AuditLog.table_name == "dashboards",
                        AuditLog.record_id == record_id)
                .order_by(AuditLog.id.asc()).all())
        return [(row.action, json.loads(row.details)) for row in rows]


def test_dashboard_if_match_parity(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        created = client.post("/api/web/v1/dashboards", json={
            "name": "Board", "scope": "PERSONAL",
            "definition_json": {"schema_version": 1, "panels": []},
        }, headers={"X-CSRF-Token": csrf})
        assert created.status_code == 201
        dashboard = created.json()
        base = {"X-CSRF-Token": csrf}

        missing = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                               json={"name": "X"}, headers=base)
        assert missing.status_code == 428
        assert missing.json()["error"]["code"] == "DASHBOARD_REVISION_REQUIRED"

        malformed = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                                 json={"name": "X"},
                                 headers={**base, "If-Match": "rev-one"})
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == "DASHBOARD_REVISION_INVALID"

        stale = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                             json={"name": "X"}, headers={**base, "If-Match": "0"})
        assert stale.status_code == 409
        error = stale.json()["error"]
        assert error["code"] == "DASHBOARD_REVISION_CONFLICT"
        assert error["details"] == {"expected": 0, "current": 1}

        unknown = client.patch("/api/web/v1/dashboards/missing",
                               json={"name": "X"}, headers={**base, "If-Match": "1"})
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "DASHBOARD_NOT_FOUND"

        empty = client.patch(f"/api/web/v1/dashboards/{dashboard['id']}",
                             json={}, headers={**base, "If-Match": "1"})
        assert empty.status_code == 200 and empty.json()["revision"] == 1

        delete_without_match = client.delete(
            f"/api/web/v1/dashboards/{dashboard['id']}", headers=base)
        assert delete_without_match.status_code == 428
        assert (delete_without_match.json()["error"]["code"]
                == "DASHBOARD_REVISION_REQUIRED")
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_tombstone_audit_and_default_pin_parity(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        definition = {"schema_version": 1, "panels": []}
        first = client.post("/api/web/v1/dashboards", json={
            "name": "Default board", "scope": "PERSONAL",
            "definition_json": definition, "is_default": True},
            headers={"X-CSRF-Token": csrf}).json()
        assert first["is_default"] is True and first["revision"] == 1

        second = client.post("/api/web/v1/dashboards", json={
            "name": "Challenger", "scope": "PERSONAL",
            "definition_json": definition, "is_default": True},
            headers={"X-CSRF-Token": csrf}).json()
        assert second["is_default"] is True

        rows = {row["name"]: row for row in client.get("/api/web/v1/dashboards").json()}
        assert rows["Default board"]["is_default"] is False
        assert rows["Default board"]["revision"] == 2
        assert rows["Challenger"]["is_default"] is True
        assert _dashboard_audits(user_id, first["id"]) == [
            ("CREATE", {"name": "Default board"})]

        renamed = client.patch(f"/api/web/v1/dashboards/{first['id']}",
                               json={"name": "Renamed board"},
                               headers={"X-CSRF-Token": csrf, "If-Match": "2"})
        assert renamed.status_code == 200 and renamed.json()["revision"] == 3
        # scope normalization always adds scope/household_id to the audited
        # field list (existing wire behavior)
        assert _dashboard_audits(user_id, first["id"]) == [
            ("CREATE", {"name": "Default board"}),
            ("UPDATE", {"fields": ["name", "scope", "household_id"]})]

        deleted = client.delete(f"/api/web/v1/dashboards/{second['id']}",
                                headers={"X-CSRF-Token": csrf, "If-Match": "1"})
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "revision": 2}
        assert _dashboard_audits(user_id, second["id"]) == [
            ("CREATE", {"name": "Challenger"}), ("DELETE", {"soft": True})]
        assert client.get(
            f"/api/web/v1/dashboards/{second['id']}").status_code == 404
        assert [row["name"] for row in
                client.get("/api/web/v1/dashboards").json()] == ["Renamed board"]
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_limit_name_and_scope_rejections(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        definition = {"schema_version": 1, "panels": []}
        headers = {"X-CSRF-Token": csrf}
        assert client.post("/api/web/v1/dashboards", json={
            "name": "Same", "scope": "PERSONAL", "definition_json": definition},
            headers=headers).status_code == 201
        conflict = client.post("/api/web/v1/dashboards", json={
            "name": "Same", "scope": "PERSONAL", "definition_json": definition},
            headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "DASHBOARD_NAME_EXISTS"

        orphan = client.post("/api/web/v1/dashboards", json={
            "name": "Orphan", "scope": "HOUSEHOLD", "definition_json": definition},
            headers=headers)
        assert orphan.status_code == 400
        assert orphan.json()["error"]["code"] == "DASHBOARD_SCOPE_INVALID"

        for index in range(1, 20):
            ok = client.post("/api/web/v1/dashboards", json={
                "name": f"Board {index:02d}", "scope": "PERSONAL",
                "definition_json": definition}, headers=headers)
            assert ok.status_code == 201, ok.status_code
        over_limit = client.post("/api/web/v1/dashboards", json={
            "name": "Board 21", "scope": "PERSONAL",
            "definition_json": definition}, headers=headers)
        assert over_limit.status_code == 400
        assert over_limit.json()["error"]["code"] == "DASHBOARD_LIMIT"
    finally:
        client.close()
        delete_user_account(user_id)


# ── Idempotency law (slice #10) ───────────────────────────────────────────────
#
# Dashboard mutations support an optional Idempotency-Key header: the command
# layer claims the key durably (actor + operation + key), replays the cached
# response for an exact retry, and maps key reuse with a different payload to
# 409 IDEMPOTENCY_KEY_REUSED (same envelope as the activity mutations).


def test_dashboard_create_retry_with_same_key_replays_same_dashboard(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        body = {"name": "Retry board", "scope": "PERSONAL",
                "definition_json": {"schema_version": 1, "panels": []}}
        headers = {"X-CSRF-Token": csrf, "Idempotency-Key": "dash-create-retry-1"}
        first = client.post("/api/web/v1/dashboards", json=body, headers=headers)
        assert first.status_code == 201
        retry = client.post("/api/web/v1/dashboards", json=body, headers=headers)
        assert retry.status_code == 201
        assert retry.json() == first.json()
        listings = client.get("/api/web/v1/dashboards").json()
        assert [row["id"] for row in listings] == [first.json()["id"]]
        assert _dashboard_audits(user_id, first.json()["id"]) == [
            ("CREATE", {"name": "Retry board"})]
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_create_key_reuse_with_different_payload_conflicts(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        headers = {"X-CSRF-Token": csrf, "Idempotency-Key": "dash-create-reuse-1"}
        first = client.post("/api/web/v1/dashboards", json={
            "name": "Original", "scope": "PERSONAL",
            "definition_json": {"schema_version": 1, "panels": []}},
            headers=headers)
        assert first.status_code == 201
        reused = client.post("/api/web/v1/dashboards", json={
            "name": "Different", "scope": "PERSONAL",
            "definition_json": {"schema_version": 1, "panels": []}},
            headers=headers)
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert [row["name"] for row in
                client.get("/api/web/v1/dashboards").json()] == ["Original"]
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_update_and_delete_retries_replay_cached_results(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        created = client.post("/api/web/v1/dashboards", json={
            "name": "Board", "scope": "PERSONAL",
            "definition_json": {"schema_version": 1, "panels": []}},
            headers={"X-CSRF-Token": csrf})
        board_id = created.json()["id"]
        update_headers = {"X-CSRF-Token": csrf, "If-Match": "1",
                          "Idempotency-Key": "dash-update-retry-1"}
        updated = client.patch(f"/api/web/v1/dashboards/{board_id}",
                               json={"name": "Renamed"}, headers=update_headers)
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        retried = client.patch(f"/api/web/v1/dashboards/{board_id}",
                               json={"name": "Renamed"}, headers=update_headers)
        assert retried.status_code == 200
        assert retried.json() == updated.json()
        assert [(action, details) for action, details in
                _dashboard_audits(user_id, board_id)] == [
            ("CREATE", {"name": "Board"}),
            ("UPDATE", {"fields": ["name", "scope", "household_id"]})]

        delete_headers = {"X-CSRF-Token": csrf, "If-Match": "2",
                          "Idempotency-Key": "dash-delete-retry-1"}
        deleted = client.delete(f"/api/web/v1/dashboards/{board_id}",
                                headers=delete_headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "revision": 3}
        retried_delete = client.delete(f"/api/web/v1/dashboards/{board_id}",
                                       headers=delete_headers)
        assert retried_delete.status_code == 200
        assert retried_delete.json() == {"deleted": True, "revision": 3}
        fresh_delete = client.delete(f"/api/web/v1/dashboards/{board_id}", headers={
            "X-CSRF-Token": csrf, "If-Match": "3",
            "Idempotency-Key": "dash-delete-fresh-1"})
        assert fresh_delete.status_code == 404
        assert fresh_delete.json()["error"]["code"] == "DASHBOARD_NOT_FOUND"
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_mutations_without_key_keep_current_behavior(tmp_path: Path):
    client, csrf, user_id = _client(tmp_path)
    try:
        body = {"name": "No key", "scope": "PERSONAL",
                "definition_json": {"schema_version": 1, "panels": []}}
        headers = {"X-CSRF-Token": csrf}
        first = client.post("/api/web/v1/dashboards", json=body, headers=headers)
        assert first.status_code == 201
        second = client.post("/api/web/v1/dashboards", json=body, headers=headers)
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "DASHBOARD_NAME_EXISTS"
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_service_commands_claim_replay_and_conflict_on_keys(tmp_path: Path):
    from services import dashboard_commands

    client, csrf, user_id = _client(tmp_path)
    try:
        definition = {"schema_version": 1, "panels": []}
        created = dashboard_commands.create_dashboard(
            user_id, name="Service retry", scope="PERSONAL",
            definition_json=definition, idempotency_key="service-create-1")
        replayed = dashboard_commands.create_dashboard(
            user_id, name="Service retry", scope="PERSONAL",
            definition_json=definition, idempotency_key="service-create-1")
        assert replayed.id == created.id
        assert replayed.revision == 1
        with pytest.raises(
                dashboard_commands.DashboardIdempotencyConflict) as conflict:
            dashboard_commands.create_dashboard(
                user_id, name="Other", scope="PERSONAL",
                definition_json=definition, idempotency_key="service-create-1")
        assert conflict.value.status == 409
        assert conflict.value.detail["code"] == "IDEMPOTENCY_KEY_REUSED"

        updated = dashboard_commands.update_dashboard(
            user_id, created.id, {"name": "Service renamed"},
            if_match="1", idempotency_key="service-update-1")
        assert updated.revision == 2
        again = dashboard_commands.update_dashboard(
            user_id, created.id, {"name": "Service renamed"},
            if_match="1", idempotency_key="service-update-1")
        assert again.id == created.id and again.revision == 2
        assert again.name == "Service renamed"

        deleted = dashboard_commands.soft_delete_dashboard(
            user_id, created.id, if_match="2", idempotency_key="service-delete-1")
        assert deleted.revision == 3
        tombstone_replay = dashboard_commands.soft_delete_dashboard(
            user_id, created.id, if_match="2", idempotency_key="service-delete-1")
        assert tombstone_replay.id == created.id and tombstone_replay.revision == 3
    finally:
        client.close()
        delete_user_account(user_id)


def test_dashboard_service_commands_reject_stale_revisions(tmp_path: Path):
    from services import dashboard_commands

    client, csrf, user_id = _client(tmp_path)
    try:
        record = dashboard_commands.create_dashboard(
            user_id, name="Service board", scope="PERSONAL",
            definition_json={"schema_version": 1, "panels": []})
        assert record.revision == 1 and record.is_default is False

        with pytest.raises(dashboard_commands.DashboardRevisionRequired):
            dashboard_commands.update_dashboard(user_id, record.id, {"name": "X"})
        with pytest.raises(dashboard_commands.DashboardRevisionConflict) as conflict:
            dashboard_commands.update_dashboard(user_id, record.id, {"name": "X"},
                                                if_match="0")
        assert conflict.value.status == 409
        assert conflict.value.detail["details"] == {"expected": 0, "current": 1}

        updated = dashboard_commands.update_dashboard(
            user_id, record.id, {"name": "Serviced"}, if_match="1")
        assert updated.revision == 2 and updated.name == "Serviced"
        tombstone = dashboard_commands.soft_delete_dashboard(
            user_id, record.id, if_match="2")
        assert tombstone.revision == 3 and tombstone.is_default is False
        assert _dashboard_audits(user_id, record.id) == [
            ("CREATE", {"name": "Service board"}),
            ("UPDATE", {"fields": ["name", "scope", "household_id"]}),
            ("DELETE", {"soft": True})]
    finally:
        client.close()
        delete_user_account(user_id)
