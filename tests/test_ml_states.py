"""
ML-01 regression tests — explicit empty/candidate/active states, audited
and non-destructive transitions.

State machine under test (db-level):
  save -> candidate -> activate -> active
  deactivate -> keeps artifacts + history, idempotent
  discard(candidate) -> removes one version only, active untouched
  retrain while active -> registers a NEW version, never mutates the active row
"""

import pytest
import hashlib
from pathlib import Path

import db
from auth import hash_password
from ml.registry import activate_model, make_model_info, persist_model, register_model, clear_registry
from ml.artifacts import artifact_path, write_artifact

U = "ml01_user"
E = "ml01@example.com"
NAME = "expense_categorizer"


def _info(version_hint=0, fp="fp-A", rows=42, acc=0.87):
    return make_model_info(NAME, version_hint, rows, fp,
                           {"accuracy": acc, "auto_threshold": 0.62})


@pytest.fixture()
def user():
    db.init_db()
    if db.username_exists(U):
        db.delete_user_account(db.get_user_by_username(U)["id"])
    uid = db.create_user(U, E, hash_password("test1234"), "ML01 Tester")
    yield uid
    db.delete_user_account(uid)


def _versions(uid):
    return [m.version for m in db.list_ml_models(uid, NAME)]


# ── Core state machine ───────────────────────────────────────────────────────

def test_save_then_activate_makes_version_active(user):
    info = db.save_ml_model(user, _info())
    assert _versions(user) == [info.version]
    assert db.get_active_ml_model(user, NAME) is None      # candidate only

    db.activate_ml_model(user, NAME, info.version)
    active = db.get_active_ml_model(user, NAME)
    assert active is not None and active.version == info.version


def test_retrain_while_active_creates_new_candidate_not_mutating_active(user):
    v1 = db.save_ml_model(user, _info(fp="fp-1"))
    db.activate_ml_model(user, NAME, v1.version)
    before = db.get_active_ml_model(user, NAME)

    v2 = db.save_ml_model(user, _info(fp="fp-2", acc=0.91))
    assert v2.version == v1.version + 1                    # per-user versions
    after = db.get_active_ml_model(user, NAME)
    assert after.version == before.version                 # active untouched
    assert sorted(_versions(user)) == [v1.version, v2.version]


# ── Deactivate: non-destructive ──────────────────────────────────────────────

def test_deactivate_keeps_artifacts_and_history_and_is_idempotent(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    v1 = persist_model(_info(fp="f1"), user, b"active")
    v2 = persist_model(_info(fp="f2"), user, b"candidate")
    db.activate_ml_model(user, NAME, v1.version)

    deactivated = db.deactivate_ml_model(user, NAME)
    assert deactivated is not None and deactivated.version == v1.version
    assert db.get_active_ml_model(user, NAME) is None
    assert sorted(_versions(user)) == [v1.version, v2.version]   # history kept
    assert artifact_path(user, NAME, v1.version).exists()
    assert artifact_path(user, NAME, v2.version).exists()

    # idempotent: deactivating with nothing active is a clean no-op
    assert db.deactivate_ml_model(user, NAME) is None
    assert sorted(_versions(user)) == [v1.version, v2.version]

    # reactivation works afterwards
    db.activate_ml_model(user, NAME, v2.version)
    assert db.get_active_ml_model(user, NAME).version == v2.version


# ── Discard: candidate-only, never the active model ─────────────────────────

def test_discard_removes_one_candidate_only(user):
    v1 = db.save_ml_model(user, _info(fp="f1"))
    v2 = db.save_ml_model(user, _info(fp="f2"))
    db.activate_ml_model(user, NAME, v1.version)

    assert db.discard_ml_model_version(user, NAME, v2.version) is True
    assert _versions(user) == [v1.version]
    assert db.get_active_ml_model(user, NAME).version == v1.version


def test_discard_active_version_is_rejected(user):
    v1 = db.save_ml_model(user, _info())
    db.activate_ml_model(user, NAME, v1.version)
    with pytest.raises(ValueError):
        db.discard_ml_model_version(user, NAME, v1.version)
    assert db.get_active_ml_model(user, NAME).version == v1.version


def test_discard_unknown_version_is_false(user):
    assert db.discard_ml_model_version(user, NAME, 999) is False


def test_discard_without_active_leaves_candidates_manageable(user):
    v1 = db.save_ml_model(user, _info())
    v2 = db.save_ml_model(user, _info(fp="f2"))
    assert db.discard_ml_model_version(user, NAME, v1.version) is True
    assert _versions(user) == [v2.version]


def test_discard_removes_candidate_artifact_but_not_active(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    v1 = persist_model(_info(), user, b"active")
    v2 = persist_model(_info(fp="f2"), user, b"candidate")
    db.activate_ml_model(user, NAME, v1.version)
    assert db.discard_ml_model_version(user, NAME, v2.version) is True
    assert not artifact_path(user, NAME, v2.version).exists()
    assert artifact_path(user, NAME, v1.version).exists()


def test_activation_rejects_missing_or_tampered_artifact(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(user, NAME, 1, b"model")
    from ml.registry import ModelInfo
    info = ModelInfo(NAME, 0, 1, _info().trained_at, "fp", {"accuracy": .9}, path, digest)
    db.save_ml_model(user, info)
    tmp_path.joinpath("models", str(user), NAME, "v1.bin").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        db.activate_ml_model(user, NAME, 1)
    with db.get_session() as session:
        session.query(db.MlModel).filter_by(user_id=user, name=NAME, version=1).update({"artifact_sha256": None})
    with pytest.raises(ValueError, match="artifact metadata"):
        db.activate_ml_model(user, NAME, 1)


def test_activation_rejects_deleted_artifact(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    model = persist_model(_info(), user, b"model")
    artifact_path(user, NAME, model.version).unlink()
    with pytest.raises(FileNotFoundError):
        db.activate_ml_model(user, NAME, model.version)


def test_activation_rejects_artifact_owned_by_another_user(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    if db.username_exists("ml01_other"):
        db.delete_user_account(db.get_user_by_username("ml01_other")["id"])
    other = db.create_user("ml01_other", "ml01_other@example.com", hash_password("test1234"), "Other")
    try:
        path, digest = write_artifact(other, NAME, 1, b"other-user-model")
        own_path, own_digest = write_artifact(user, NAME, 1, b"own-model")
        info = _info()
        db.save_ml_model(user, type(info)(NAME, 0, 1, info.trained_at, "fp", info.metrics,
                                          own_path, own_digest))
        with db.get_session() as session:
            session.query(db.MlModel).filter_by(user_id=user, name=NAME, version=1).update(
                {"artifact_path": str(path)})
        with pytest.raises(ValueError, match="canonical"):
            db.activate_ml_model(user, NAME, 1)
    finally:
        db.delete_user_account(other)


def test_discard_never_unlinks_tampered_db_path(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    candidate = persist_model(_info(), user, b"candidate")
    outside = tmp_path / "must-keep.bin"
    outside.write_bytes(b"do not delete")
    with db.get_session() as session:
        session.query(db.MlModel).filter_by(user_id=user, name=NAME, version=candidate.version).update(
            {"artifact_path": str(outside)})
    assert db.discard_ml_model_version(user, NAME, candidate.version) is True
    assert outside.exists()


def test_retention_never_unlinks_tampered_db_path(user, monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    for index in range(4):
        persist_model(_info(fp=f"fp-{index}"), user, f"candidate-{index}".encode())
    outside = tmp_path / "retention-must-keep.bin"
    outside.write_bytes(b"do not delete")
    with db.get_session() as session:
        session.query(db.MlModel).filter_by(user_id=user, name=NAME, version=1).update(
            {"artifact_path": str(outside)})
    persist_model(_info(fp="fp-4"), user, b"candidate-4")
    assert outside.exists()


def test_save_rejects_incomplete_and_noncanonical_artifact_metadata(user, tmp_path):
    from ml.registry import ModelInfo
    info = _info()
    with pytest.raises(ValueError, match="artifact metadata"):
        db.save_ml_model(user, ModelInfo(NAME, 0, 1, info.trained_at, "fp", info.metrics, "x", None))
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x")
    with pytest.raises(ValueError, match="canonical"):
        db.save_ml_model(user, ModelInfo(NAME, 0, 1, info.trained_at, "fp", info.metrics,
                                         str(outside), hashlib.sha256(b"x").hexdigest()))


def test_direct_save_requires_existing_matching_artifact(user, monkeypatch, tmp_path):
    from ml.registry import ModelInfo
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    info = _info()
    missing = artifact_path(user, NAME, 1)
    with pytest.raises(FileNotFoundError):
        db.save_ml_model(user, ModelInfo(NAME, 0, 1, info.trained_at, "fp", info.metrics,
                                         str(missing), hashlib.sha256(b"model").hexdigest()))
    path, digest = write_artifact(user, NAME, 1, b"actual")
    with pytest.raises(ValueError, match="hash mismatch"):
        db.save_ml_model(user, ModelInfo(NAME, 0, 1, info.trained_at, "fp", info.metrics,
                                         path, hashlib.sha256(b"different").hexdigest()))


def test_direct_save_accepts_existing_artifact_and_preserves_hash(user, monkeypatch, tmp_path):
    from ml.registry import ModelInfo
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    info = _info()
    path, digest = write_artifact(user, NAME, 1, b"actual")
    saved = db.save_ml_model(user, ModelInfo(NAME, 0, 1, info.trained_at, "fp", info.metrics,
                                             path, digest))
    assert saved.artifact_path == path
    assert saved.artifact_sha256 == digest


def test_ml_reader_queries_reject_malformed_identity(user):
    with pytest.raises(ValueError, match="ML identity"):
        db.list_ml_models(user, "../escape")
    with pytest.raises(ValueError, match="ML identity"):
        db.get_active_ml_model(user, "../escape")
    with pytest.raises(ValueError, match="ML identity"):
        db.get_ml_feedback(0)


def test_legacy_rows_without_artifacts_are_retained_and_activatable(user):
    versions = [db.save_ml_model(user, _info()).version for _ in range(5)]
    assert _versions(user) == versions
    db.activate_ml_model(user, NAME, versions[0])
    assert db.get_active_ml_model(user, NAME).version == versions[0]


@pytest.mark.parametrize("operation", [
    lambda uid: db.save_ml_model(uid, _info()),
    lambda uid: db.activate_ml_model(uid, NAME, 1),
    lambda uid: db.discard_ml_model_version(uid, NAME, 1),
])
def test_lifecycle_rejects_malformed_identity_before_query(user, operation):
    with pytest.raises(ValueError, match="ML identity"):
        operation(-1)


@pytest.mark.parametrize(("name", "version"), [
    ("../escape", 1),
    (NAME, 0),
    (NAME, -1),
])
def test_lifecycle_rejects_malformed_model_identity_before_query(user, name, version):
    with pytest.raises(ValueError, match="ML identity"):
        db.activate_ml_model(user, name, version)


def test_in_memory_activation_rejects_malformed_artifact_metadata():
    from ml.registry import ModelInfo
    clear_registry()
    info = make_model_info("memory_model", 1, 1, "fp", {"f1": .9})
    with pytest.raises(ValueError, match="artifact metadata"):
        register_model(ModelInfo(info.name, info.version, info.trained_rows, info.trained_at,
                                 info.dataset_fingerprint, info.metrics, "x", None))


def test_in_memory_activation_verifies_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(1, "memory_model", 1, b"model")
    info = make_model_info("memory_model", 1, 1, "fp", {"f1": .9})
    clear_registry()
    register_model(type(info)(info.name, info.version, info.trained_rows, info.trained_at,
                              info.dataset_fingerprint, info.metrics, path, digest))
    assert activate_model("memory_model", 1).artifact_sha256 == digest
    Path(path).unlink()
    with pytest.raises(FileNotFoundError):
        activate_model("memory_model", 1)
    clear_registry()


# ── Audited transitions ──────────────────────────────────────────────────────

def test_transitions_are_audited(user):
    import json as _json
    v1 = db.save_ml_model(user, _info())
    db.activate_ml_model(user, NAME, v1.version)
    db.deactivate_ml_model(user, NAME)
    db.discard_ml_model_version(user, NAME, v1.version)

    log = db.get_audit_log(user)
    actions = set(log["action"])
    assert {"UPDATE", "DELETE"} <= actions
    upd = log[(log["action"] == "UPDATE")
              & (log["table_name"] == "ml_models")]
    assert len(upd) >= 1
    details = _json.loads(upd.iloc[0]["details"] or "{}")
    assert details["action"] == "deactivate"


# ── UI contract: the three states are rendered explicitly ────────────────────

def test_settings_page_renders_all_three_states_in_source():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1].joinpath(
        "app_pages", "settings.py").read_text(encoding="utf-8")
    # EMPTY state explains what happens next and the keyword fallback…
    # (#23: the fallback wording moved into the dynamic ml_status_line.)
    assert "No trained model yet" in src
    assert "ml_status_line" in src
    import forecasting as _fc
    assert "Keyword rules" in _fc.ml_status_line(None, 0)
    # …ACTIVE state shows status, metrics and a non-destructive deactivate…
    assert ":green-badge[Active]" in src
    assert "Deactivate" in src
    assert "nothing was deleted" in src
    # …CANDIDATE state awaits explicit review with activate/discard…
    assert "Candidate" in src and "awaiting your review" in src
    assert '"Activate"' in src and '"Discard"' in src
    # …metrics are formatted (percent formatting helper present)…
    assert "_fmt_metrics" in src
    assert ":.0%" in src
    # …and automatic training is described accurately.
    assert "never goes live on its" in src
