"""Wave 8-A — desktop ML-model management backend.

Over-HTTP tests against the REAL desktop app (server.desktop.app.create_app,
session bootstrap mirroring tests/test_desktop_api.py): the ML routes are
registered beside the activity routes so the parity pin — activation upgrades
GET /activity/categorization/suggest from keyword fallback to the model — is
exercised end to end.

Surface (parity target: app_pages/settings.py tab_ml, the legacy ML-01 UI):

* GET /api/web/v1/ml/models — the legacy tab's data assembly as a STRICT
  allowlist (extra="forbid"): per-name groups with the ACTIVE row, the
  CANDIDATE (newest version when it differs), the verbatim candidate status
  strings, the full version history, the ml_status_line composition and the
  labelled-expense count. Artifact paths/hashes NEVER appear (server
  filesystem paths are not wire data).
* POST /ml/models/{model_id}/activate | /deactivate | /discard — CSRF-guarded
  mutations with an OPTIONAL Idempotency-Key delegating to
  services/ml_commands.py (claim-first durable idempotency, DEFAULT
  release_on_error, client-payload-only hash) which wraps the audited db
  delegates (db.activate_ml_model / db.deactivate_ml_model /
  db.discard_ml_model_version) with their exact guard semantics.

Candidates are seeded THE REAL WAY: enough labelled expenses plus one call
through the live suggest path (services.bank_import_commands.suggest_category
→ forecasting._active_categorizer), which trains and registers the
expense_categorizer candidate on the current dataset fingerprint — the same
registration the legacy app performs on demand.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.app import app as desktop_app_module

NAME = "expense_categorizer"

# Status-line compositions of forecasting.ml_status_line (verbatim pins).
STATUS_EMPTY = ("Keyword rules only — 10 more labelled expenses until a "
                "candidate can train (then activate it above).")
STATUS_READY = ("Keyword rules only — enough labelled expenses exist for a "
                "candidate; activate it above to enable ML.")
STATUS_ACTIVE_V1 = ("ML model v1 active — suggestions come from your own "
                    "history.")


def _web_user(tmp_path, label: str):
    """Real-app session bootstrap (tests/test_desktop_api.py pattern)."""
    db.init_db()
    username = f"desktop_ml_{label}_{uuid.uuid4().hex[:8]}"
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("password123"), f"ML User {label}")
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], int(user_id)


def _add_labelled(user_id: int, description: str, category: str, n: int = 6):
    """Seed labelled expenses through the real storage path (db.add_expense)."""
    for i in range(n):
        db.add_expense(user_id, {
            "date": date(2026, 9, 1 + i), "description": description,
            "category": category, "subcategory": "",
            "amount": 10.0 + i, "currency": "EUR", "amount_eur": 10.0 + i,
        })


def _train_candidate(user_id: int) -> dict:
    """Drive the REAL on-demand training path: one suggest call trains the
    categorizer on the current labelled set and registers the candidate
    (forecasting._active_categorizer → ml.registry.register_model)."""
    from services import bank_import_commands as bic
    return bic.suggest_category(user_id, "hofer market run")


def _models(client: TestClient) -> dict:
    response = client.get("/api/web/v1/ml/models")
    assert response.status_code == 200, response.json()
    return response.json()


def _suggest(client: TestClient, description: str) -> dict:
    response = client.get("/api/web/v1/activity/categorization/suggest",
                          params={"description": description})
    assert response.status_code == 200, response.json()
    return response.json()


def _revisions(client: TestClient) -> dict[int, int]:
    return {v["id"]: v["revision"] for group in _models(client)["models"]
            for v in group["versions"]}


def _post(client: TestClient, path: str, csrf: str | None = "t", key=None,
          revision: int | None = None):
    """POST with If-Match; without ``revision``, the current one is read."""
    if revision is None:
        revision = _revisions(client).get(int(path.split("/")[-2]), 0)
    headers = {"If-Match": str(revision)}
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(path, headers=headers, json={})


# ── GET /ml/models: the strict allowlist ──────────────────────────────────────

def test_ml_models_empty_state_closed_set_and_status_line(tmp_path):
    client, _csrf, _uid = _web_user(tmp_path, "empty")
    try:
        body = _models(client)
        assert set(body) == {"models", "active_model_id", "status_line",
                             "labelled_count"}
        assert body["models"] == []
        assert body["active_model_id"] is None
        assert body["labelled_count"] == 0
        assert body["status_line"] == STATUS_EMPTY
    finally:
        client.close()
        db.delete_user_account(_uid)


def test_ml_models_candidate_shape_and_status_line(tmp_path):
    client, _csrf, uid = _web_user(tmp_path, "shape")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)

        body = _models(client)
        assert body["labelled_count"] == 12
        assert body["status_line"] == STATUS_READY
        assert body["active_model_id"] is None
        assert len(body["models"]) == 1
        group = body["models"][0]
        assert set(group) == {"name", "active", "active_stale", "candidate",
                              "candidate_status", "versions"}
        assert group["name"] == NAME
        assert group["active"] is None
        assert group["active_stale"] is False
        assert group["candidate_status"] == "New candidate awaiting your review"
        candidate = group["candidate"]
        assert set(candidate) == {"id", "name", "version", "trained_rows",
                                  "trained_at", "dataset_fingerprint",
                                  "metrics", "is_active", "revision"}
        assert candidate["name"] == NAME
        assert candidate["version"] == 1
        assert candidate["is_active"] is False
        assert candidate["trained_rows"] == 12
        assert set(candidate["metrics"]) == {
            "accuracy", "precision", "recall", "f1", "test_rows", "auto_threshold"}
        assert candidate["metrics"]["accuracy"] == 1.0
        assert candidate["metrics"]["test_rows"] == 2
        assert group["versions"] == [candidate]
        # server filesystem details never reach the wire
        raw = client.get("/api/web/v1/ml/models").text
        assert "artifact" not in raw
        assert str(tmp_path) not in raw
    finally:
        client.close()
        db.delete_user_account(uid)


# ── A model without a passed test does not choose (NJO-141) ───────────────────

@pytest.mark.parametrize(("label", "status_line"), [
    ("untested", "Keyword rules only — the newest candidate is not tested yet "
     "(a test needs 12 labelled expenses, with at least 2 categories in the "
     "older ones)."),
    ("weak", "Keyword rules only — the newest candidate is not good enough yet "
     "(it did not reach 95% correct on your newest expenses)."),
])
def test_model_without_a_passed_test_leaves_the_choice_to_keywords(
        tmp_path, label, status_line):
    client, csrf, uid = _web_user(tmp_path, label)
    try:
        if label == "untested":
            _add_labelled(uid, "hofer market run", "Groceries", n=5)
            _add_labelled(uid, "trattoria dolce vita", "Dining Out", n=5)
        else:
            # The newest 2 of 12 have a category the older ones contradict.
            for day in range(1, 13):
                db.add_expense(uid, {
                    "date": date(2026, 9, day),
                    "description": "hofer market run" if day % 2 else "trattoria dolce vita",
                    "category": ("Travel" if day > 10 else
                                 "Groceries" if day % 2 else "Dining Out"),
                    "subcategory": "", "amount": 10.0, "currency": "EUR",
                    "amount_eur": 10.0})
        _train_candidate(uid)
        body = _models(client)
        assert body["status_line"] == status_line
        candidate = body["models"][0]["candidate"]
        assert "auto_threshold" not in candidate["metrics"]

        activated = _post(client, f"/api/web/v1/ml/models/{candidate['id']}/activate", csrf)
        assert activated.status_code == 200, activated.json()
        after = _suggest(client, "hofer market run")
        assert after["source"] == "keywords" and after["confidence"] is None
        assert _models(client)["status_line"] == status_line.replace(
            "Keyword rules only — the newest candidate is",
            "Keyword rules choose the category — the active ML model v1 is")
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Activate → suggest upgrades from keyword to model ─────────────────────────

def test_activate_upgrades_suggest_from_keywords_to_model(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "upgrade")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")

        before = _suggest(client, "hofer market run")
        assert before["source"] == "keywords"
        assert before["model_version"] is None

        model_id = _models(client)["models"][0]["candidate"]["id"]
        activated = _post(client, f"/api/web/v1/ml/models/{model_id}/activate",
                          csrf)
        assert activated.status_code == 200, activated.json()
        assert activated.json()["changed"] is True
        assert activated.json()["message"] == f"{NAME} v1 activated."
        assert activated.json()["affected_ids"] == [str(model_id)]
        # the model lifecycle revision, not the data revision
        assert activated.json()["revision"] == 1
        assert activated.json()["version"] == 1

        after = _suggest(client, "hofer market run")
        assert after["source"] == "classifier"
        assert after["category"] == "Groceries"
        assert after["confidence"] is not None and after["confidence"] >= 0.5
        assert after["model_version"] == 4  # CATEGORIZER_MODEL_VERSION

        body = _models(client)
        assert body["status_line"] == STATUS_ACTIVE_V1
        assert body["active_model_id"] == model_id
        group = body["models"][0]
        assert group["active"]["id"] == model_id
        assert group["active"]["is_active"] is True
        assert group["candidate"] is None
        assert group["candidate_status"] is None
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Deactivate: back to keywords, non-destructive, idempotent ─────────────────

def test_deactivate_returns_to_keywords_and_keeps_history(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "deactivate")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)
        model_id = _models(client)["models"][0]["candidate"]["id"]
        assert _post(client, f"/api/web/v1/ml/models/{model_id}/activate",
                     csrf).status_code == 200
        assert _suggest(client, "hofer market run")["source"] == "classifier"

        deactivated = _post(client,
                            f"/api/web/v1/ml/models/{model_id}/deactivate",
                            csrf)
        assert deactivated.status_code == 200, deactivated.json()
        assert deactivated.json() == {
            "changed": True, "revision": 2, "version": 1,
            "affected_ids": [str(model_id)], "undo_token": None,
            "message": "Model deactivated — nothing was deleted.",
        }
        # suggestions degrade back to the keyword map...
        assert _suggest(client, "hofer market run")["source"] == "keywords"
        # ...and NOTHING was deleted (history kept — the legacy promise)
        body = _models(client)
        group = body["models"][0]
        assert group["active"] is None
        assert [v["version"] for v in group["versions"]] == [1]
        assert group["candidate"]["version"] == 1
        assert body["status_line"] == STATUS_READY

        # idempotent: deactivating with nothing active is a clean no-op
        again = _post(client, f"/api/web/v1/ml/models/{model_id}/deactivate",
                      csrf)
        assert again.status_code == 200
        assert again.json()["changed"] is False
        assert [v["version"] for v in _models(client)["models"][0]["versions"]] == [1]
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Discard: one candidate only, never the active model ───────────────────────

def test_discard_removes_one_candidate_never_the_active(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "discard")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)
        v1_id = _models(client)["models"][0]["candidate"]["id"]
        assert _post(client, f"/api/web/v1/ml/models/{v1_id}/activate",
                     csrf).status_code == 200

        # a new labelled expense changes the fingerprint → next suggest
        # registers a NEW candidate version (the active row is untouched)
        _add_labelled(uid, "weekly market run", "Groceries", n=1)
        _train_candidate(uid)
        group = _models(client)["models"][0]
        assert group["active"]["version"] == 1
        assert group["active_stale"] is True   # data changed since training
        assert group["candidate"]["version"] == 2
        assert (group["candidate_status"]
                == "Candidate v2 — newer than the active v1")
        v2_id = group["candidate"]["id"]

        discarded = _post(client, f"/api/web/v1/ml/models/{v2_id}/discard",
                          csrf)
        assert discarded.status_code == 200, discarded.json()
        assert discarded.json() == {
            "changed": True, "revision": 2, "version": 2,
            "affected_ids": [str(v2_id)], "undo_token": None,
            "message": "Candidate discarded.",
        }
        group = _models(client)["models"][0]
        assert [v["version"] for v in group["versions"]] == [1]
        assert group["active"]["version"] == 1        # active untouched
        assert group["candidate"] is None

        # discarding the same version again: the row is gone → 404 guard
        gone = _post(client, f"/api/web/v1/ml/models/{v2_id}/discard", csrf)
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "MODEL_NOT_FOUND"
    finally:
        client.close()
        db.delete_user_account(uid)


def test_discard_active_is_rejected_with_exact_guard_message(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "discard-active")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)
        model_id = _models(client)["models"][0]["candidate"]["id"]
        assert _post(client, f"/api/web/v1/ml/models/{model_id}/activate",
                     csrf).status_code == 200

        rejected = _post(client, f"/api/web/v1/ml/models/{model_id}/discard",
                         csrf)
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "MODEL_STATE_CONFLICT"
        assert rejected.json()["error"]["message"] == \
            "cannot discard the active model — deactivate it first"
        # the active model survived the rejected discard
        assert _models(client)["models"][0]["active"]["id"] == model_id
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Two-user isolation ────────────────────────────────────────────────────────

def test_other_user_cannot_activate_foreign_model(tmp_path):
    client_a, _csrf_a, uid_a = _web_user(tmp_path, "iso-a")
    client_b, _csrf_b, uid_b = _web_user(tmp_path, "iso-b")
    try:
        _add_labelled(uid_a, "hofer market run", "Groceries")
        _add_labelled(uid_a, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid_a)
        foreign_id = _models(client_a)["models"][0]["candidate"]["id"]

        for action in ("activate", "deactivate", "discard"):
            hijack = _post(client_b,
                           f"/api/web/v1/ml/models/{foreign_id}/{action}",
                           _csrf_b)
            assert hijack.status_code == 404
            assert hijack.json()["error"]["code"] == "MODEL_NOT_FOUND"
            assert hijack.json()["error"]["message"] == "Model not found."
        # A's model is untouched; B's surface is empty
        assert _models(client_a)["models"][0]["candidate"]["id"] == foreign_id
        assert _models(client_b)["models"] == []
    finally:
        client_a.close()
        client_b.close()
        db.delete_user_account(uid_a)
        db.delete_user_account(uid_b)


# ── Idempotency ───────────────────────────────────────────────────────────────

def test_activate_idempotency_replay_byte_identical_no_double_write(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "idem")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)
        # a new labelled expense changes the fingerprint → the next training
        # pass registers a SECOND candidate version
        _add_labelled(uid, "weekly market run", "Groceries", n=1)
        _train_candidate(uid)
        group = _models(client)["models"][0]
        v1_id = group["versions"][0]["id"]
        v2_id = group["versions"][1]["id"]

        first = _post(client, f"/api/web/v1/ml/models/{v1_id}/activate", csrf,
                      key="ml-1", revision=0)
        assert first.status_code == 200, first.json()
        rows_before = len(db.list_ml_models(uid, NAME))
        active_before = db.get_active_ml_model(uid, NAME).version

        replay = _post(client, f"/api/web/v1/ml/models/{v1_id}/activate", csrf,
                       key="ml-1", revision=0)
        assert replay.status_code == 200
        assert replay.json() == first.json()          # byte-identical replay
        assert db.get_active_ml_model(uid, NAME).version == active_before
        assert len(db.list_ml_models(uid, NAME)) == rows_before

        # same key, different payload → the typed reuse conflict
        mismatch = _post(client, f"/api/web/v1/ml/models/{v2_id}/activate",
                         csrf, key="ml-1")
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Audited transitions (the delegates' own audit truth) ──────────────────────

def test_transitions_are_audited_with_version_and_revision(tmp_path):
    import json as _json
    client, csrf, uid = _web_user(tmp_path, "audit")
    try:
        _add_labelled(uid, "hofer market run", "Groceries")
        _add_labelled(uid, "trattoria dolce vita", "Dining Out")
        _train_candidate(uid)
        model_id = _models(client)["models"][0]["candidate"]["id"]
        assert _post(client, f"/api/web/v1/ml/models/{model_id}/activate",
                     csrf).status_code == 200
        assert _post(client,
                     f"/api/web/v1/ml/models/{model_id}/deactivate",
                     csrf).status_code == 200
        assert _post(client, f"/api/web/v1/ml/models/{model_id}/discard",
                     csrf).status_code == 200

        log = db.get_audit_log(uid)
        ml_rows = log[log["table_name"] == "ml_models"]
        updates = ml_rows[ml_rows["action"] == "UPDATE"]
        deletes = ml_rows[ml_rows["action"] == "DELETE"]
        details = {d["action"]: d for d in map(_json.loads, updates["details"])}
        assert details == {
            "activate": {"action": "activate", "version": 1, "revision": 1},
            "deactivate": {"action": "deactivate", "was_version": 1,
                           "revision": 2}}
        assert set(ml_rows["record_id"]) == {f"{NAME}:v1"}
        assert len(deletes) == 1        # the discard
        discard = _json.loads(deletes.iloc[0]["details"])
        assert discard["action"] == "discard_candidate"
        assert (discard["version"], discard["revision"]) == (1, 3)
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Two sessions of one user: stale requests (NJO-9) ──────────────────────────

def _second_session(tmp_path, uid: int):
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore
    client = TestClient(create_app(
        session_store=DesktopSessionStore(startup_secret="second-secret"),
        assets_root=tmp_path))
    client.post("/api/web/v1/session/exchange", json={"secret": "second-secret"})
    with db.get_session() as s:
        username = s.query(db.User.username).filter_by(id=uid).scalar()
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"]


def _save(uid: int, fingerprint: str):
    from ml.registry import make_model_info
    return db.save_ml_model(uid, make_model_info(
        NAME, 0, 10, fingerprint, {"accuracy": 0.9}))


def test_stale_requests_conflict_and_change_nothing(tmp_path):
    client_a, csrf_a, uid = _web_user(tmp_path, "stale")
    client_b, csrf_b = _second_session(tmp_path, uid)
    try:
        for fingerprint in ("f1", "f2", "f3"):
            _save(uid, fingerprint)
        v1, v2, v3 = [v["id"] for v in _models(client_a)["models"][0]["versions"]]
        assert _post(client_a, f"/api/web/v1/ml/models/{v1}/activate",
                     csrf_a).status_code == 200
        seen_by_a = _revisions(client_a)[v1]
        assert _post(client_b, f"/api/web/v1/ml/models/{v2}/activate",
                     csrf_b).status_code == 200
        audits = len(db.get_audit_log(uid))

        for model_id, action in ((v1, "deactivate"), (v3, "activate"),
                                 (v3, "discard")):
            # a failed attempt frees its key, so the retry is rejected again
            for _attempt in range(2):
                stale = _post(client_a, f"/api/web/v1/ml/models/{model_id}/{action}",
                              csrf_a, key=f"stale-{action}", revision=seen_by_a)
                assert stale.status_code == 409, action
                assert stale.json()["error"]["code"] == "MODEL_REVISION_CONFLICT"
                assert stale.json()["error"]["details"] == {
                    "expected": seen_by_a, "current": seen_by_a + 1}
        assert db.get_active_ml_model(uid, NAME).version == 2
        assert [m.version for m in db.list_ml_models(uid, NAME)] == [1, 2, 3]
        assert len(db.get_audit_log(uid)) == audits

        # a current revision still cannot deactivate a version that is not active
        wrong = _post(client_a, f"/api/web/v1/ml/models/{v1}/deactivate", csrf_a)
        assert wrong.status_code == 409
        assert wrong.json()["error"]["code"] == "MODEL_STATE_CONFLICT"
        assert db.get_active_ml_model(uid, NAME).version == 2
    finally:
        client_a.close()
        client_b.close()
        db.delete_user_account(uid)


def test_deactivate_replay_does_not_touch_a_newer_active_model(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "replay")
    try:
        _save(uid, "f1")
        _save(uid, "f2")
        v1, v2 = [v["id"] for v in _models(client)["models"][0]["versions"]]
        _post(client, f"/api/web/v1/ml/models/{v1}/activate", csrf)
        path = f"/api/web/v1/ml/models/{v1}/deactivate"
        first = _post(client, path, csrf, key="off", revision=1)
        assert first.status_code == 200
        _post(client, f"/api/web/v1/ml/models/{v2}/activate", csrf)
        audits = len(db.get_audit_log(uid))

        replay = _post(client, path, csrf, key="off", revision=1)
        assert replay.status_code == 200
        assert replay.json() == first.json()
        assert db.get_active_ml_model(uid, NAME).version == 2
        assert len(db.get_audit_log(uid)) == audits
    finally:
        client.close()
        db.delete_user_account(uid)


@pytest.mark.parametrize("keep_v1", [True, False])
def test_reused_version_and_row_id_do_not_accept_a_stale_revision(
        tmp_path, keep_v1):
    """A new model can get the version and SQLite row id of a discarded one."""
    client, csrf, uid = _web_user(tmp_path, "reuse")
    try:
        if keep_v1:
            _save(uid, "f1")
        old = _save(uid, "old")
        old_id = max(_revisions(client))
        path = f"/api/web/v1/ml/models/{old_id}"
        seen = _revisions(client)[old_id]
        assert _post(client, f"{path}/discard", csrf).status_code == 200
        new = _save(uid, "new")
        assert new.version == old.version
        assert max(_revisions(client)) == old_id

        assert _post(client, f"{path}/activate", csrf,
                     revision=seen).status_code == 409
        assert db.get_active_ml_model(uid, NAME) is None
    finally:
        client.close()
        db.delete_user_account(uid)


def test_if_match_is_required_and_must_be_a_revision(tmp_path):
    client, csrf, uid = _web_user(tmp_path, "if-match")
    try:
        _save(uid, "f1")
        model_id = next(iter(_revisions(client)))
        for action in ("activate", "deactivate", "discard"):
            path = f"/api/web/v1/ml/models/{model_id}/{action}"
            missing = client.post(path, headers={"X-CSRF-Token": csrf}, json={})
            assert missing.status_code == 428
            assert missing.json()["error"]["code"] == "MODEL_REVISION_REQUIRED"
            invalid = _post(client, path, csrf, revision="abc")
            assert invalid.status_code == 400
            assert invalid.json()["error"]["code"] == "MODEL_REVISION_INVALID"
    finally:
        client.close()
        db.delete_user_account(uid)


# ── Auth, CSRF, wrong method ──────────────────────────────────────────────────

def test_ml_routes_require_authentication():
    with TestClient(desktop_app_module) as client:
        response = client.get("/api/web/v1/ml/models")
        assert response.status_code == 401
        assert response.json() == {
            "error": {"code": "UNAUTHENTICATED",
                      "message": "Authentication required", "details": None}}
        for path in ("/api/web/v1/ml/models/1/activate",
                     "/api/web/v1/ml/models/1/deactivate",
                     "/api/web/v1/ml/models/1/discard"):
            response = client.post(path, json={})
            assert response.status_code == 401, path
            assert response.json() == {
                "error": {"code": "UNAUTHENTICATED",
                          "message": "Authentication required",
                          "details": None}}


def test_ml_mutations_require_csrf(tmp_path):
    client, csrf_token, uid = _web_user(tmp_path, "csrf")
    try:
        # read control: the session alone is enough for the GET
        assert client.get("/api/web/v1/ml/models").status_code == 200
        for path in ("/api/web/v1/ml/models/1/activate",
                     "/api/web/v1/ml/models/1/deactivate",
                     "/api/web/v1/ml/models/1/discard"):
            response = client.post(path, json={})
            assert response.status_code == 403, path
            assert response.json() == {
                "error": {"code": "CSRF_INVALID",
                          "message": "CSRF token is missing or invalid",
                          "details": None}}
        # positive control: with the token the request reaches the service —
        # an unknown id is the typed 404, never an auth failure
        guarded = _post(client, "/api/web/v1/ml/models/999999/activate",
                        csrf_token)
        assert guarded.status_code == 404
        assert guarded.json()["error"]["code"] == "MODEL_NOT_FOUND"
    finally:
        client.close()
        db.delete_user_account(uid)


def test_ml_routes_wrong_method_uses_exact_envelope(tmp_path):
    client, _csrf, uid = _web_user(tmp_path, "405")
    try:
        for method, path in (
            ("post", "/api/web/v1/ml/models"),
            ("delete", "/api/web/v1/ml/models"),
            ("get", "/api/web/v1/ml/models/1/activate"),
            ("delete", "/api/web/v1/ml/models/1/discard"),
        ):
            response = getattr(client, method)(path)
            assert response.status_code == 405, path
            assert response.json() == {
                "error": {"code": "METHOD_NOT_ALLOWED",
                          "message": "Method not allowed", "details": None}}
        # non-integer ids are a transport validation error, not a 404 —
        # the CSRF header lets the request reach path validation
        response = client.post("/api/web/v1/ml/models/abc/activate", json={},
                               headers={"X-CSRF-Token": _csrf})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        client.close()
        db.delete_user_account(uid)


def test_many_versions_serve_beyond_any_list_cap(tmp_path):
    """The version list is uncapped (read-serves-stored, the audit_log/travel
    precedent): rows accumulate per dataset-fingerprint change and storage
    prunes only artifact-carrying ones, so a count-capped response model
    would eventually 500 the whole GET. 55 versions seeded directly as a
    read-fixture (db.log_audit precedent — driving 55 real fingerprint
    changes through the training path is impractical); the read must serve
    every stored version."""
    client, _csrf, uid = _web_user(tmp_path, "many")
    try:
        with db.get_session() as s:
            for v in range(1, 56):
                s.add(db.MlModel(user_id=uid, name=NAME, version=v,
                                 trained_rows=10 + v,
                                 dataset_fingerprint=f"fp-{v}",
                                 metrics={"accuracy": 0.9},
                                 active=(v == 55)))
        body = _models(client)
        group = next(g for g in body["models"] if g["name"] == NAME)
        assert len(group["versions"]) == 55
        assert [v["version"] for v in group["versions"]] == list(range(1, 56))
        assert group["active"] is not None
        assert group["active"]["version"] == 55
        assert body["active_model_id"] == group["active"]["id"]
    finally:
        client.close()
        db.delete_user_account(uid)
