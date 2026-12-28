"""Wave 5G-G2 — desktop Household mutations backend.

Bare-app FastAPI tests mirroring tests/test_desktop_plan_terms.py: the route
module is registered on a stub app with a stub principal and a stub CSRF
dependency. Envelope codes are read from response.json()["detail"]["code"];
pydantic rejections use the project VALIDATION_ERROR envelope. Two users get
their own clients where isolation matters (membership, owner guards,
actor-scoped idempotency claims).

The service under test (services/household_commands.py wrappers) owns the
ENTIRE idempotency lifecycle via services/idempotency.run_idempotent
(DEFAULT release_on_error=True — the 5E-0b _PostCommitGuard keeps claims on
post-commit failures as an engine invariant) and delegates every write to the
db household delegates (db.py:3874-4197), whose exact legacy guard messages
are pinned here verbatim. Legacy Streamlit behavior stays byte-identical;
this surface adds only the claim-first idempotency + wire envelopes.

NOTE: no household db delegate carries a revision parameter, so this surface
has NO optimistic-concurrency (revision) check — membership_revision is
delegately-managed and exposed read-only on GET /household (reported gap).
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
from auth import hash_password
from domain.errors import validation_error as _validation_error


def _user(suffix: str) -> int:
    username = f"household_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), f"User {suffix}")


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    from server.desktop.household import register_household_routes
    register_household_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _post(client: TestClient, path: str, body=None, key=None):
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(path, headers=headers,
                       json=body if body is not None else {})


def _create(client: TestClient, name="Smiths", key=None):
    return _post(client, "/api/web/v1/household", {"name": name}, key)


def _join(client: TestClient, code: str, key=None):
    return _post(client, "/api/web/v1/household/join",
                 {"invite_code": code}, key)


def _members(user_id: int) -> list[dict]:
    info = db.get_household_by_member(user_id)
    return db.get_household_members(info["id"]) if info else []


# ── GET /household enrichment (decision 3) ────────────────────────────────────

def test_combined_spending_counts_current_members_only():
    from datetime import date
    db.init_db()
    users = [_user("spend-owner"), _user("spend-member"), _user("spend-outside")]
    try:
        for user_id, category, amount in zip(
                users, ("Groceries", "Travel", "Travel"), (70.0, 30.0, 999.0)):
            db.add_expense(user_id, {
                "date": date(2026, 1, 5), "category": category, "description": "x",
                "amount": amount, "currency": "EUR", "amount_eur": amount})
        with _client(users[0]) as client:
            code = _create(client, "Spenders").json()["invite_code"]
            assert _join(_client(users[1]), code).status_code == 200

            def spending():
                view = client.get("/api/web/v1/household").json()["household"]
                return view["spending_by_category"], view["spending_by_member"]

            assert spending() == (
                [{"category": "Groceries", "amount_eur": 70.0},
                 {"category": "Travel", "amount_eur": 30.0}],
                [{"member_id": users[0], "amount_eur": 70.0},
                 {"member_id": users[1], "amount_eur": 30.0}])
            db.leave_household(users[1])
            assert spending() == (
                [{"category": "Groceries", "amount_eur": 70.0}],
                [{"member_id": users[0], "amount_eur": 70.0}])
    finally:
        for user_id in users:
            db.delete_user_account(user_id)


def test_get_household_exposes_owner_invite_and_prefs_and_null_state():
    db.init_db()
    owner = _user("get-owner")
    member = _user("get-member")
    try:
        with _client(owner) as client:
            assert client.get("/api/web/v1/household").json() == {
                "household": None}
            created = _create(client, "Viewers")
            assert created.status_code == 200
            code = created.json()["invite_code"]
            assert _join(_client(member), code).status_code == 200
            view = client.get("/api/web/v1/household").json()["household"]
        assert view["name"] == "Viewers"
        assert view["owner_id"] == owner
        assert view["invite_code"] == code
        assert view["membership_revision"] == 2
        assert view["share_prefs"] == {"expenses": "editable",
                                       "budgets": "hidden",
                                       "income": "hidden",
                                       "loans": "hidden"}
        assert [m["id"] for m in view["members"]] == [owner, member]
        # invite_code exposure to MEMBERS (legacy parity, decision 3)
        with _client(member) as client:
            member_view = client.get("/api/web/v1/household").json()["household"]
        assert member_view["invite_code"] == code
        assert member_view["owner_id"] == owner
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


# ── Full lifecycle: create → join → share prefs → kick → leave ────────────────

def test_full_lifecycle_create_join_shareprefs_kick_leave_owner_transfer():
    db.init_db()
    owner = _user("life-owner")
    member = _user("life-member")
    try:
        with _client(owner) as client:
            created = _create(client, "  Smiths  ")
        assert created.status_code == 200, created.json()
        body = created.json()
        code = body["invite_code"]
        assert len(code) == 8
        assert body["changed"] is True
        assert body["message"] == "Household created!"
        household_id = db.get_household_by_member(owner)["id"]
        assert body["affected_ids"] == [str(household_id)]
        # name is stripped by the service validate (legacy strips the input)
        assert db.get_household_by_member(owner)["name"] == "Smiths"

        # second user joins (lowercase input — the delegate normalizes)
        with _client(member) as client:
            joined = _join(client, code.lower())
        assert joined.status_code == 200, joined.json()
        assert joined.json()["message"] == "Joined household!"
        assert joined.json()["invite_code"] == code
        assert len(_members(owner)) == 2

        # owner updates the share config; the change is visible to the member
        with _client(owner) as client:
            saved = _post(client, "/api/web/v1/household/share-prefs",
                          {"prefs": {"budgets": "visible",
                                     "income": "editable"}})
        assert saved.status_code == 200, saved.json()
        assert saved.json()["changed"] is True
        assert saved.json()["message"] == "Sharing updated for everyone."
        with _client(member) as client:
            member_view = client.get("/api/web/v1/household").json()["household"]
        assert member_view["share_prefs"]["budgets"] == "visible"
        assert member_view["share_prefs"]["income"] == "editable"
        assert member_view["share_prefs"]["expenses"] == "editable"

        # owner kicks the member (legacy toast wording with the display name)
        display = db.get_user_by_username(f"household_life-member")["display_name"]
        with _client(owner) as client:
            kicked = _post(client,
                           f"/api/web/v1/household/members/{member}/kick")
        assert kicked.status_code == 200, kicked.json()
        assert kicked.json()["message"] == \
            f"{display} removed from the household."
        assert kicked.json()["affected_ids"] == [str(member)]
        with _client(member) as client:
            assert client.get("/api/web/v1/household").json() == {
                "household": None}
        assert len(_members(owner)) == 1

        # the invite code persists after a kick — the member can rejoin
        with _client(member) as client:
            assert _join(client, code).status_code == 200
        assert len(_members(owner)) == 2

        # OWNER-leave: ownership transfers to the next-lowest member and the
        # household survives (legacy parity)
        with _client(owner) as client:
            left = _post(client, "/api/web/v1/household/leave")
        assert left.status_code == 200, left.json()
        assert left.json()["message"] == "You left the household."
        with _client(member) as client:
            view = client.get("/api/web/v1/household").json()["household"]
        assert view["owner_id"] == member
        assert len(_members(member)) == 1

        # last member leaving dissolves the household: the code dies with it
        old_code = view["invite_code"]
        with _client(member) as client:
            assert _post(client, "/api/web/v1/household/leave").status_code == 200
        with _client(owner) as client:
            dead = _join(client, old_code)
        assert dead.status_code == 404
        assert dead.json()["detail"]["message"] == \
            "Invalid invite code. Please check and try again."
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


# ── Guard messages, pinned EXACTLY (legacy wording) ───────────────────────────

def test_create_guards_are_exact():
    db.init_db()
    owner = _user("guard-create-a")
    member = _user("guard-create-b")
    try:
        with _client(owner) as client:
            empty = _create(client, "   ")
            assert empty.status_code == 422
            assert empty.json()["detail"] == {
                "code": "MUTATION_REJECTED",
                "message": "Please enter a household name."}
            assert _create(client).status_code == 200
            dup = _create(client, "Second")
        assert dup.status_code == 409
        assert dup.json()["detail"] == {
            "code": "ALREADY_IN_HOUSEHOLD",
            "message": "Leave the current household before creating another."}
        with _client(member) as client:
            no_name = _post(client, "/api/web/v1/household", {})
            assert no_name.status_code == 422
            assert no_name.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


def test_join_guards_are_exact():
    db.init_db()
    user = _user("guard-join")
    try:
        with _client(user) as client:
            bad = _join(client, "ZZZZZZ99")
        assert bad.status_code == 404
        assert bad.json()["detail"] == {
            "code": "INVALID_INVITE_CODE",
            "message": "Invalid invite code. Please check and try again."}
        assert db.get_household_by_member(user) is None
    finally:
        db.delete_user_account(user)


def test_kick_guards_are_exact():
    db.init_db()
    owner = _user("guard-kick-owner")
    member = _user("guard-kick-member")
    outsider = _user("guard-kick-out")
    loner = _user("guard-kick-loner")
    try:
        with _client(owner) as client:
            code = _create(client).json()["invite_code"]
        assert _join(_client(member), code).status_code == 200

        # non-owner kick → 403 with the delegate's exact PermissionError
        with _client(member) as client:
            denied = _post(client,
                           f"/api/web/v1/household/members/{owner}/kick")
        assert denied.status_code == 403
        assert denied.json()["detail"] == {
            "code": "HOUSEHOLD_FORBIDDEN",
            "message": "Only the household owner can remove members."}

        # owner self-kick is blocked (legacy hides the button; the delegate
        # guards it) — use Leave instead
        with _client(owner) as client:
            self_kick = _post(client,
                              f"/api/web/v1/household/members/{owner}/kick")
        assert self_kick.status_code == 422
        assert self_kick.json()["detail"] == {
            "code": "MUTATION_REJECTED",
            "message": "Owners cannot kick themselves — use Leave."}

        # kicking someone from ANOTHER household
        with _client(owner) as client:
            outsider_kick = _post(
                client, f"/api/web/v1/household/members/{outsider}/kick")
        assert outsider_kick.status_code == 422
        assert outsider_kick.json()["detail"] == {
            "code": "MUTATION_REJECTED",
            "message": "That person isn't a member of your household."}

        # kick without any household — the same no-membership envelope as the
        # share-prefs / regenerate guards
        with _client(loner) as client:
            lonely = _post(client,
                           f"/api/web/v1/household/members/{owner}/kick")
        assert lonely.status_code == 404
        assert lonely.json()["detail"] == {
            "code": "HOUSEHOLD_NOT_FOUND",
            "message": "You don't belong to a household."}
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)
        db.delete_user_account(outsider)
        db.delete_user_account(loner)


def test_share_prefs_guards_are_exact():
    db.init_db()
    owner = _user("guard-prefs-owner")
    member = _user("guard-prefs-member")
    loner = _user("guard-prefs-loner")
    try:
        with _client(owner) as client:
            code = _create(client).json()["invite_code"]
        assert _join(_client(member), code).status_code == 200

        with _client(member) as client:
            denied = _post(client, "/api/web/v1/household/share-prefs",
                           {"prefs": {"budgets": "visible"}})
        assert denied.status_code == 403
        assert denied.json()["detail"] == {
            "code": "HOUSEHOLD_FORBIDDEN",
            "message": "Only the household owner can change sharing settings."}

        with _client(owner) as client:
            invalid = _post(client, "/api/web/v1/household/share-prefs",
                            {"prefs": {"budgets": "telepathy"}})
        assert invalid.status_code == 422
        assert invalid.json()["detail"] == {
            "code": "MUTATION_REJECTED",
            "message": "Invalid share level 'telepathy' for budgets."}

        # expenses are skipped by the delegate (always editable) and unknown
        # areas are ignored — nothing changes → changed=false no-op
        with _client(owner) as client:
            noop = _post(client, "/api/web/v1/household/share-prefs",
                         {"prefs": {"expenses": "hidden",
                                    "nonsense": "visible"}})
        assert noop.status_code == 200
        assert noop.json()["changed"] is False
        assert noop.json()["message"] == "Sharing settings unchanged."

        # no household → the 404 membership guard
        with _client(loner) as client:
            lonely = _post(client, "/api/web/v1/household/share-prefs",
                           {"prefs": {"budgets": "visible"}})
        assert lonely.status_code == 404
        assert lonely.json()["detail"] == {
            "code": "HOUSEHOLD_NOT_FOUND",
            "message": "You don't belong to a household."}
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)
        db.delete_user_account(loner)


# ── Invite regeneration revokes the old code (any member, legacy parity) ──────

def test_invite_regenerate_invalidates_old_code():
    db.init_db()
    owner = _user("regen-owner")
    member = _user("regen-member")
    newcomer = _user("regen-new")
    loner = _user("regen-loner")
    try:
        with _client(owner) as client:
            old_code = _create(client).json()["invite_code"]
        assert _join(_client(member), old_code).status_code == 200

        # any MEMBER may rotate (legacy renders the button to every member)
        with _client(member) as client:
            rotated = _post(client, "/api/web/v1/household/invite/regenerate")
        assert rotated.status_code == 200, rotated.json()
        new_code = rotated.json()["invite_code"]
        assert rotated.json()["message"] == \
            "Invite code rotated — the old one no longer works."
        assert new_code != old_code
        # the GET view shows the NEW code to every member
        with _client(owner) as client:
            view = client.get("/api/web/v1/household").json()["household"]
        assert view["invite_code"] == new_code

        # the OLD code is dead
        with _client(newcomer) as client:
            stale = _join(client, old_code)
        assert stale.status_code == 404
        assert stale.json()["detail"]["message"] == \
            "Invalid invite code. Please check and try again."
        # the NEW code works
        assert _join(_client(newcomer), new_code).status_code == 200

        # a user without a household cannot rotate
        with _client(loner) as client:
            lonely = _post(client, "/api/web/v1/household/invite/regenerate")
        assert lonely.status_code == 404
        assert lonely.json()["detail"] == {
            "code": "HOUSEHOLD_NOT_FOUND",
            "message": "You don't belong to a household."}
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)
        db.delete_user_account(newcomer)
        db.delete_user_account(loner)


# ── Two-household data isolation ──────────────────────────────────────────────

def test_two_households_are_isolated():
    db.init_db()
    a_owner = _user("iso-a-owner")
    b_owner = _user("iso-b-owner")
    b_member = _user("iso-b-member")
    try:
        with _client(a_owner) as client:
            code_a = _create(client, "House A").json()["invite_code"]
        with _client(b_owner) as client:
            code_b = _create(client, "House B").json()["invite_code"]
        assert _join(_client(b_member), code_b).status_code == 200

        # each side sees ONLY its own household
        with _client(a_owner) as client:
            view_a = client.get("/api/web/v1/household").json()["household"]
        assert view_a["name"] == "House A"
        assert [m["id"] for m in view_a["members"]] == [a_owner]
        with _client(b_member) as client:
            view_b = client.get("/api/web/v1/household").json()["household"]
        assert view_b["name"] == "House B"
        assert {m["id"] for m in view_b["members"]} == {b_owner, b_member}

        # cross-household kick hits the membership guard, never touches B
        with _client(a_owner) as client:
            cross = _post(client,
                          f"/api/web/v1/household/members/{b_member}/kick")
        assert cross.status_code == 422
        assert cross.json()["detail"]["message"] == \
            "That person isn't a member of your household."
        assert {m["id"] for m in _members(b_member)} == {b_owner, b_member}

        # share-pref changes stay scoped to the acting owner's household
        with _client(a_owner) as client:
            assert _post(client, "/api/web/v1/household/share-prefs",
                         {"prefs": {"budgets": "visible"}}).status_code == 200
        with _client(b_owner) as client:
            view_b = client.get("/api/web/v1/household").json()["household"]
        assert view_b["share_prefs"]["budgets"] == "hidden"

        # DELEGATE TRUTH PIN: joining another household's code while already
        # a member is a SWITCH (db.join_household demotes the leaver's
        # household dashboards and transfers/deletes the old household) —
        # only CREATE is blocked while in a household.
        with _client(b_member) as client:
            switch = _join(client, code_a)
        assert switch.status_code == 200
        assert db.get_household_by_member(b_member)["name"] == "House A"
        # the old household survives with its owner, one member down
        remaining = _members(b_owner)
        assert [m["id"] for m in remaining] == [b_owner]
        assert db.get_household_by_member(b_owner)["name"] == "House B"
    finally:
        db.delete_user_account(a_owner)
        db.delete_user_account(b_owner)
        db.delete_user_account(b_member)


# ── Idempotency: committed replays, key reuse, burn-safe rejections ───────────

def test_create_idempotency_replay_and_key_reuse():
    db.init_db()
    owner = _user("idem-create")
    other = _user("idem-create-other")
    try:
        with _client(owner) as client:
            first = _create(client, "Idem House", key="hh-create-1")
            replay = _create(client, "Idem House", key="hh-create-1")
            mismatch = _create(client, "Other House", key="hh-create-1")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()      # byte-identical replay
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        # NO duplicate household: the owner still has exactly one membership
        info = db.get_household_by_member(owner)
        assert info["name"] == "Idem House"
        assert replay.json()["invite_code"] == info["invite_code"]
        assert len(_members(owner)) == 1

        # claims are ACTOR-scoped: the same key is a fresh intent for another
        # user, and scopes are per-operation (join ≠ create)
        with _client(other) as client:
            theirs = _create(client, "Idem House", key="hh-create-1")
            assert theirs.status_code == 200
            join_same_key = _join(
                client, db.get_household_by_member(owner)["invite_code"],
                key="hh-create-1")
        assert join_same_key.status_code == 200
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(other)


def test_join_idempotency_replay_makes_no_duplicate_member():
    db.init_db()
    owner = _user("idem-join-owner")
    member = _user("idem-join-member")
    try:
        with _client(owner) as client:
            code = _create(client).json()["invite_code"]
        with _client(member) as client:
            first = _join(client, code, key="hh-join-1")
            replay = _join(client, code, key="hh-join-1")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert len(_members(owner)) == 2        # no duplicate membership
        assert db.get_household_by_member(member)["id"] \
            == db.get_household_by_member(owner)["id"]
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


def test_same_key_retry_after_rejection_rejects_again_then_succeeds():
    """PIN: the invalid-invite-code rejection raises PRE-commit → the claim
    is released (default release_on_error=True) → the same-key retry sees
    the SAME 404, never a burned 409 — and once the code becomes valid the
    same key executes normally."""
    db.init_db()
    owner = _user("retry-join-owner")
    joiner = _user("retry-join-member")
    try:
        with _client(owner) as client:
            code = _create(client).json()["invite_code"]
        with _client(joiner) as client:
            first = _join(client, "WRONG123", key="hh-retry-1")
            retry = _join(client, "WRONG123", key="hh-retry-1")
            assert first.status_code == retry.status_code == 404
            assert first.json()["detail"] == retry.json()["detail"]
            assert db.get_household_by_member(joiner) is None
            # the released claim still works for the real intent
            ok = _join(client, code, key="hh-retry-1")
        assert ok.status_code == 200
        assert len(_members(owner)) == 2
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(joiner)


def test_kick_replay_and_owner_transfer_noop_safety():
    db.init_db()
    owner = _user("idem-kick-owner")
    member = _user("idem-kick-member")
    try:
        with _client(owner) as client:
            code = _create(client).json()["invite_code"]
        assert _join(_client(member), code).status_code == 200
        with _client(owner) as client:
            first = _post(client, f"/api/web/v1/household/members/{member}/kick",
                          key="hh-kick-1")
            replay = _post(client, f"/api/web/v1/household/members/{member}/kick",
                           key="hh-kick-1")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert _members(owner) and len(_members(owner)) == 1
        with _client(member) as client:
            assert client.get("/api/web/v1/household").json() == {
                "household": None}
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


# ── Requests at the same moment (NJO-58) ──────────────────────────────────────

def _at_once(*calls):
    """Run the calls in threads that start together; return the status codes."""
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait()
        return call().status_code

    with ThreadPoolExecutor(len(calls)) as pool:
        return sorted(pool.map(run, calls))


def test_creating_at_the_same_moment_makes_one_household():
    uid = _user("race_create")
    client = _client(uid)
    with db.get_session() as s:
        before = s.query(db.Household).count()
    statuses = _at_once(*[lambda: _create(client)] * 8)
    assert statuses == [200] + [409] * 7
    with db.get_session() as s:
        assert s.query(db.Household).count() == before + 1


def test_last_members_leaving_at_the_same_moment_removes_the_household():
    for _ in range(5):
        owner, member = _user("race_owner"), _user("race_member")
        code = _create(_client(owner)).json()["invite_code"]
        assert _join(_client(member), code).status_code == 200
        household_id = db.get_household_by_member(owner)["id"]
        assert _at_once(*[
            lambda client=_client(uid): _post(client, "/api/web/v1/household/leave")
            for uid in (owner, member)]) == [200, 200]
        with db.get_session() as s:
            assert s.get(db.Household, household_id) is None


def test_new_invite_code_while_leaving_is_not_a_server_error():
    for _ in range(10):
        client = _client(_user("race_invite"))
        assert _create(client).status_code == 200
        statuses = _at_once(
            lambda: _post(client, "/api/web/v1/household/leave"),
            lambda: _post(client, "/api/web/v1/household/invite/regenerate"))
        assert statuses in ([200, 200], [200, 404])
