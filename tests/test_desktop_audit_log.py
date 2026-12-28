"""Wave 5G unit G4 — desktop Audit log home (GET /api/web/v1/audit-log).

Bare-app FastAPI tests mirroring tests/test_desktop_wealth.py: the route
module (server/desktop/audit_log.py) is registered on a stub app with a
stub principal; reads carry no CSRF dependency; pydantic rejections use
the project VALIDATION_ERROR envelope (response.json()["error"]["code"]).

All audit rows are seeded through REAL service calls (deposit_to_goal,
rename_goal, add/delete/restore expense) — never direct log_audit writes
— so every pinned row shape is the one production mutations produce.
create_user itself writes one baseline "REGISTER" row per user, which the
count pins account for.

One deliberate exception (#52): the oversized-row pin seeds through
db.log_audit directly, because no service command can emit a >160-char
action — that test simulates a legacy row to prove the read serves
whatever is stored instead of failing the whole response.

via_agent seeding: add_expense/delete_expense log action "AGENT"
(discriminator 1), while restore_expense logs action "RESTORE" with a
details blob containing the quoted key "via" (services/commands.py:2542)
— discriminator 2, reachable on a NON-AGENT action only through the real
audit path this file uses.
"""

from datetime import date

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import services.commands as cmd
import services.savings_commands as sc
from services.savings_edit_commands import _live_rows, goal_revision
from auth import hash_password
from domain.errors import validation_error as _validation_error

JAN1 = date(2026, 1, 1)

_ROW_FIELDS = {"id", "timestamp", "action", "table_name", "details",
               "via_agent"}


def _user(suffix: str) -> int:
    username = f"audit_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    from server.desktop.audit_log import register_audit_log_routes
    register_audit_log_routes(app, web_current_user)
    return TestClient(app)


def _income(user_id, amount, d=JAN1, source="Salary"):
    db.add_income(user_id, {
        "date": d, "source": source, "income_type": source,
        "budgeted": amount, "budgeted_eur": amount,
        "actual": amount, "actual_eur": amount, "currency": "EUR", "notes": "",
    })


def _seed_goal(user_id, goal="Car", amount=1500.0):
    """Income + a service-level goal deposit (unallocated->goal, FIN-04)."""
    _income(user_id, amount + 500.0)
    cmd.deposit_to_goal(user_id, goal, amount, entry_date=JAN1)


def _rename_goal(user_id, old_name, new_name):
    with db.get_session() as session:
        revision = goal_revision(_live_rows(session, user_id, old_name))
    sc.rename_goal(user_id, old_name=old_name, new_name=new_name,
                   if_match=revision)


def _seed_agent_rows(user_id, description="Coffee", amount_eur=4.5):
    """Real agent-mutation path: AGENT add, AGENT delete, then a RESTORE
    row whose details carry the "via" key (the details-only discriminator)."""
    added = cmd.add_expense(user_id, description=description,
                            amount_eur=amount_eur)
    expense_id = str(added.affected_ids[0])
    cmd.delete_expense(user_id, expense_id)
    cmd.restore_expense(user_id, expense_id)
    return expense_id


# ── Row shapes, ordering, raw details, the via_agent matrix ──────────────────

def test_audit_log_row_shapes_via_agent_matrix_and_order():
    db.init_db()
    user_id = _user("shape")
    try:
        _seed_goal(user_id, goal="Car", amount=1500.0)   # CREATE savings
        _rename_goal(user_id, "Car", "Van")              # RENAME savings_goal
        _seed_agent_rows(user_id)                        # AGENT x2 + RESTORE

        with _client(user_id) as client:
            response = client.get("/api/web/v1/audit-log")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"rows", "count"}
        assert body["count"] == len(body["rows"])

        by_action: dict[str, list[dict]] = {}
        for row in body["rows"]:
            assert set(row) == _ROW_FIELDS
            assert isinstance(row["id"], int)
            assert isinstance(row["details"], str)
            # timestamps serialize as ISO strings (latest first below)
            date.fromisoformat(row["timestamp"][:10])
            by_action.setdefault(row["action"], []).append(row)

        # every seeded service mutation is on the sheet. _seed_goal seeds
        # TWO CREATE rows (db.add_income audits its income row too) and the
        # first expense write lazily seeds the user's taxonomy:
        # REGISTER + CREATE income + CREATE savings + RENAME
        # + CREATE user_taxonomy + AGENT x2 + RESTORE
        assert set(by_action) == {"REGISTER", "CREATE", "RENAME",
                                  "AGENT", "RESTORE"}
        assert {"income", "savings"}.issubset(
            {row["table_name"] for row in by_action["CREATE"]})

        # via_agent matrix, exactly the legacy _is_agent discriminators:
        agent_rows = by_action["AGENT"]
        assert len(agent_rows) == 2
        assert all(row["via_agent"] is True for row in agent_rows)
        assert all('"via"' in row["details"] for row in agent_rows)

        restore = by_action["RESTORE"][0]
        assert restore["via_agent"] is True          # '"via"' in details…
        assert restore["action"] != "AGENT"          # …on a NON-AGENT action

        for action in ("REGISTER", "RENAME"):
            rows = by_action[action]
            assert len(rows) == 1
            assert rows[0]["via_agent"] is False     # no "AGENT", no '"via"'
        assert all(row["via_agent"] is False for row in by_action["CREATE"])

        # details are the RAW stored string (json.dumps of the service
        # payload), not a re-serialized object
        savings_row = next(row for row in by_action["CREATE"]
                           if row["table_name"] == "savings")
        assert savings_row["details"].startswith("{")
        assert '"goal"' in savings_row["details"]

        # latest first: the RESTORE (last mutation) heads the list
        assert body["rows"][0]["action"] == "RESTORE"
        timestamps = [row["timestamp"] for row in body["rows"]]
        assert timestamps == sorted(timestamps, reverse=True)
    finally:
        db.delete_user_account(user_id)


# ── Action filter: exact match within the window ─────────────────────────────

def test_audit_log_action_filter_is_exact_match():
    db.init_db()
    user_id = _user("filter")
    try:
        _seed_goal(user_id, goal="Car", amount=100.0)
        _rename_goal(user_id, "Car", "Van")
        with _client(user_id) as client:
            exact = client.get("/api/web/v1/audit-log",
                               params={"action": "RENAME"})
            case_mismatch = client.get("/api/web/v1/audit-log",
                                       params={"action": "rename"})
            missing = client.get("/api/web/v1/audit-log",
                                 params={"action": "PURCHASE"})
        assert exact.status_code == 200
        rows = exact.json()["rows"]
        assert exact.json()["count"] == len(rows) == 1
        assert rows[0]["action"] == "RENAME"
        assert rows[0]["table_name"] == "savings_goal"
        assert '"new_name"' in rows[0]["details"]

        # exact-match means case-sensitive and substring-hostile
        assert case_mismatch.json() == {"rows": [], "count": 0}
        assert missing.json() == {"rows": [], "count": 0}
    finally:
        db.delete_user_account(user_id)


# ── agent_only toggle ─────────────────────────────────────────────────────────

def test_audit_log_agent_only_toggles_via_agent_rows_in_and_out():
    db.init_db()
    user_id = _user("agent")
    try:
        _seed_goal(user_id, goal="Car", amount=100.0)
        _seed_agent_rows(user_id)
        with _client(user_id) as client:
            everyone = client.get("/api/web/v1/audit-log")
            agents = client.get("/api/web/v1/audit-log",
                                params={"agent_only": "true"})
            default_flag = client.get("/api/web/v1/audit-log",
                                      params={"agent_only": "false"})
        assert everyone.status_code == agents.status_code == 200

        all_rows = everyone.json()["rows"]
        # the non-agent sheet: REGISTER + CREATE income + CREATE savings
        # (+ CREATE user_taxonomy on the first expense write)
        assert {row["action"] for row in all_rows} == {
            "REGISTER", "CREATE", "AGENT", "RESTORE"}
        assert everyone.json()["count"] == len(all_rows)

        agent_rows = agents.json()["rows"]
        assert agents.json()["count"] == len(agent_rows) == 3
        assert all(row["via_agent"] is True for row in agent_rows)
        # the RESTORE row rides the details discriminator into the toggle
        assert {row["action"] for row in agent_rows} == {"AGENT", "RESTORE"}
        # the toggle drops exactly the non-agent rows
        assert {row["id"] for row in agent_rows} < {
            row["id"] for row in all_rows}
        assert not any(row["via_agent"] is False for row in agent_rows)

        # agent_only defaults to false: unfiltered == explicitly false
        assert default_flag.json() == everyone.json()
    finally:
        db.delete_user_account(user_id)


# ── Limit window: default 200, cap 1000, count == post-cap length ────────────

def test_audit_log_limit_cap_default_and_count_pins_post_cap_length():
    db.init_db()
    user_id = _user("limit")
    try:
        _seed_goal(user_id, goal="Ping", amount=100.0)
        # 210 real audited renames (ping-pong) -> 213 rows total:
        # REGISTER + CREATE income + CREATE savings + 210 RENAME
        for index in range(210):
            current = "Ping" if index % 2 == 0 else "Pong"
            _rename_goal(user_id, current,
                         "Pong" if index % 2 == 0 else "Ping")
        with _client(user_id) as client:
            default = client.get("/api/web/v1/audit-log")
            everything = client.get("/api/web/v1/audit-log",
                                    params={"limit": 1000})
            one = client.get("/api/web/v1/audit-log", params={"limit": 1})
        assert default.status_code == everything.status_code == one.status_code == 200

        # the legacy page's window: latest 200 by default
        assert default.json()["count"] == len(default.json()["rows"]) == 200
        assert everything.json()["count"] == len(everything.json()["rows"]) == 213
        assert one.json()["count"] == len(one.json()["rows"]) == 1

        # the window keeps the NEWEST rows: the default's first row equals
        # the limit=1 head, and the oldest REGISTER row falls off it
        assert (default.json()["rows"][0]
                == one.json()["rows"][0])
        assert "REGISTER" not in [row["action"] for row in default.json()["rows"]]
        assert everything.json()["rows"][-1]["action"] == "REGISTER"

        # the cap applies before the filters: agent_only cannot resurrect
        # rows the window dropped
        with _client(user_id) as client:
            tail = client.get("/api/web/v1/audit-log",
                              params={"limit": 1, "agent_only": "true"})
        assert tail.status_code == 200
        assert tail.json() == {"rows": [], "count": 0}   # newest row is a RENAME
    finally:
        db.delete_user_account(user_id)


# ── Two-user isolation (audit is per-user, never household-wide) ─────────────

def test_audit_log_two_user_isolation():
    db.init_db()
    first, second = _user("iso-a"), _user("iso-b")
    try:
        _seed_goal(first, goal="Car", amount=100.0)
        _seed_agent_rows(first, description="Espresso")
        _seed_goal(second, goal="House", amount=300.0)
        with _client(first) as client:
            body_a = client.get("/api/web/v1/audit-log").json()
        with _client(second) as client:
            body_b = client.get("/api/web/v1/audit-log").json()

        # B's audit sheet is NOT a superset window over A's data: B never
        # sees an agent-path row (AGENT or the via-details RESTORE), and
        # B's own sheet is only REGISTER + CREATE income + CREATE savings
        assert not any(row["action"] in ("AGENT", "RESTORE")
                       for row in body_b["rows"])
        assert {row["action"] for row in body_b["rows"]} == {"REGISTER", "CREATE"}
        assert {row["table_name"] for row in body_b["rows"]} == {
            "users", "income", "savings"}
        assert any(row["action"] == "RESTORE" for row in body_a["rows"])
        # content isolation: each sheet mentions only its own goals/items
        assert all('"goal": "House"' in row["details"]
                   for row in body_b["rows"] if row["table_name"] == "savings")
        assert not any('"goal": "House"' in row["details"]
                       for row in body_a["rows"])
        assert not any("Espresso" in row["details"] for row in body_b["rows"])
        assert {row["id"] for row in body_a["rows"]}.isdisjoint(
            {row["id"] for row in body_b["rows"]})
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


# ── #52 fail-open read path: oversized legacy rows serve intact ──────────────

def test_audit_log_serves_oversized_legacy_action_rows_intact():
    """#52: db.AuditLog.action/table_name are UNBOUNDED String columns, so a
    legacy row may hold values longer than the old response-model
    Field(max_length=160) caps — which failed response validation and took
    down the ENTIRE read (one bad row -> no audit page) instead of
    degrading. Rows are served exactly as stored: 200, full strings, count
    unchanged. Seeded via db.log_audit directly (see module docstring): no
    service command can emit an action this long, so the delegate every
    real audit write goes through is used as a read-fixture."""
    db.init_db()
    user_id = _user("wide")
    try:
        _seed_goal(user_id, goal="Car", amount=100.0)   # 3 real baseline rows
        oversized_action = "LEGACY_" + "X" * 200        # 207 chars > 160
        oversized_table = "T" * 161
        with db.get_session() as session:
            db.log_audit(session, user_id, oversized_action, oversized_table,
                         "legacy-1", {"via": "legacy-import"})
        with _client(user_id) as client:
            response = client.get("/api/web/v1/audit-log")
        assert response.status_code == 200
        body = response.json()
        assert body["count"] == len(body["rows"])
        # the oversized row is IN the window and served byte-intact
        rows = [row for row in body["rows"]
                if row["action"] == oversized_action]
        assert len(rows) == 1
        assert rows[0]["table_name"] == oversized_table
        assert rows[0]["action"] == oversized_action
        # the baseline rows around it are unaffected (no partial payload)
        assert {row["action"] for row in body["rows"]} >= {
            "REGISTER", "CREATE", oversized_action}
    finally:
        db.delete_user_account(user_id)


# ── Transport validation ──────────────────────────────────────────────────────

def test_audit_log_bad_params_are_validation_envelope():
    db.init_db()
    user_id = _user("bad")
    try:
        with _client(user_id) as client:
            for bad in ({"limit": 0}, {"limit": 1001}, {"limit": -3},
                        {"agent_only": "maybe"}):
                response = client.get("/api/web/v1/audit-log", params=bad)
                assert response.status_code == 422, bad
                assert response.json()["error"]["code"] == "VALIDATION_ERROR", bad
    finally:
        db.delete_user_account(user_id)
