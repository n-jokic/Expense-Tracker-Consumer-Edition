import hashlib
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ml.artifacts import (artifact_path, canonical_artifact_path, load_verified,
                          remove_artifact, write_artifact)
from ml.registry import make_model_info, persist_model
from ml.registry import activate_model, clear_registry, register_model
import db
from auth import hash_password


def test_persist_guard_serializes_processes(monkeypatch, tmp_path):
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(tmp_path))
    script = (
        "from ml.registry import _persist_guard\n"
        "print('started', flush=True)\n"
        "with _persist_guard():\n"
        "    print('acquired', flush=True)\n"
    )
    from ml.registry import _persist_guard
    process = None
    try:
        with _persist_guard():
            process = subprocess.Popen(
                [sys.executable, "-c", script],
                cwd=Path(__file__).resolve().parents[1],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=os.environ.copy(),
            )
            assert process.stdout is not None
            assert process.stdout.readline().strip() == "started"
            with pytest.raises(subprocess.TimeoutExpired):
                process.communicate(timeout=.25)
        output, error = process.communicate(timeout=5)
        assert process.returncode == 0, error
        assert "acquired" in output
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()


def test_atomic_round_trip_and_hash_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path)
    path, digest = write_artifact(7, "categorizer", 3, b"serialized-model")
    assert artifact_path(7, "categorizer", 3) == tmp_path / "7" / "categorizer" / "v3.bin"
    assert digest == hashlib.sha256(b"serialized-model").hexdigest()
    assert load_verified(path, digest) == b"serialized-model"
    tmp_path.joinpath("7", "categorizer", "v3.bin").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_verified(path, digest)


def test_direct_write_is_create_only(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path)
    path, digest = write_artifact(7, "categorizer", 3, b"first")
    with pytest.raises(FileExistsError):
        write_artifact(7, "categorizer", 3, b"second")
    assert Path(path).read_bytes() == b"first"
    assert digest == hashlib.sha256(b"first").hexdigest()


def test_missing_artifact_is_rejected(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_verified(tmp_path / "missing.bin", "0" * 64)


def test_artifact_identity_and_out_of_tree_loads_are_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    for args in ((0, "categorizer", 1), (1, "../escape", 1), (1, ".", 1),
                 (1, "..", 1), (1, "categorizer", 0)):
        with pytest.raises(ValueError, match="identity"):
            artifact_path(*args)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"model")
    with pytest.raises(ValueError, match="outside"):
        load_verified(outside, hashlib.sha256(b"model").hexdigest())


def test_load_rejects_dot_components_before_normalization(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(7, "categorizer", 1, b"model")
    path = Path(path)
    dotted = path.parent / ".." / path.parent.name / path.name
    with pytest.raises(ValueError, match="outside"):
        load_verified(dotted, digest)


def test_canonical_path_rejects_literal_dot_component_before_normalization(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    dotted = os.path.join(str(tmp_path / "models"), ".", "7", "categorizer", "v1.bin")
    with pytest.raises(ValueError, match="canonical"):
        canonical_artifact_path(dotted, 7, "categorizer", 1)


def test_persist_guard_is_reentrant_and_initializes_lock_byte(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    from ml.registry import _persist_guard
    with _persist_guard():
        with _persist_guard():
            pass
    lock = tmp_path / "models" / ".persist.lock"
    assert lock.read_bytes()[:1] == b"0"


@pytest.mark.parametrize("component", ["0", "07"])
def test_load_rejects_noncanonical_user_component(monkeypatch, tmp_path, component):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(7, "categorizer", 1, b"model")
    malformed = Path(str(path).replace(f"{os.sep}7{os.sep}", f"{os.sep}{component}{os.sep}"))
    malformed.parent.mkdir(parents=True, exist_ok=True)
    malformed.write_bytes(b"model")
    with pytest.raises(ValueError):
        load_verified(malformed, digest)


@pytest.mark.parametrize("filename", ["v01.bin", "v0.bin", "v-1.bin", "v1.txt"])
def test_load_rejects_noncanonical_version_component(monkeypatch, tmp_path, filename):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(7, "categorizer", 1, b"model")
    malformed = Path(path).with_name(filename)
    malformed.write_bytes(b"model")
    with pytest.raises(ValueError):
        load_verified(malformed, digest)


def test_windows_lock_reopen_transient_failure_retries(monkeypatch, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows lock path only")
    import ml.registry as registry

    class Stream:
        def __init__(self, fail_read=False):
            self.fail_read = fail_read
            self.closed = False

        def seek(self, *_args):
            pass

        def read(self, *_args):
            if self.fail_read:
                self.fail_read = False
                raise PermissionError(13, "temporarily unavailable")
            return b"0"

        def close(self):
            self.closed = True

        def fileno(self):
            return 1

    streams = iter((Stream(fail_read=True), PermissionError(13, "temporarily unavailable"), Stream()))
    def fake_open(*_args, **_kwargs):
        stream = next(streams)
        if isinstance(stream, Exception):
            raise stream
        return stream
    monkeypatch.setattr(registry, "open", fake_open, raising=False)
    monkeypatch.setattr(registry, "time", type("Clock", (), {
        "monotonic": staticmethod(lambda: 0),
        "sleep": staticmethod(lambda _seconds: None),
    }))
    monkeypatch.setattr("ml.artifacts._reject_windows_reparse", lambda *_args: None)
    monkeypatch.setattr("ml.artifacts._mkdir_windows_checked", lambda *_args: None)
    monkeypatch.setattr(registry, "os", type("OS", (), {"name": "nt"}))
    monkeypatch.setitem(sys.modules, "msvcrt", type("Msvcrt", (), {
        "LK_NBLCK": 1,
        "LK_UNLCK": 2,
        "locking": staticmethod(lambda *_args: None),
    }))
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    with registry._persist_guard():
        pass


def test_windows_reparse_artifact_cleanup_warns_and_skips(monkeypatch, tmp_path, caplog):
    import ml.artifacts as artifacts
    monkeypatch.setattr(artifacts, "model_dir", lambda: tmp_path / "models")
    monkeypatch.setattr(artifacts.os, "name", "nt")
    monkeypatch.setattr(artifacts, "_reject_windows_reparse", lambda *_args: None)
    monkeypatch.setattr(artifacts, "_is_reparse", lambda _path: True)
    with caplog.at_level("WARNING", logger="ml.artifacts"):
        remove_artifact(7, "categorizer", 3)
    assert "user 7 model categorizer v3" in caplog.text


def test_persist_model_is_isolated_and_retains_active_history(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    db.init_db()
    names = ("artifact_user_a", "artifact_user_b")
    for name in names:
        if db.username_exists(name):
            db.delete_user_account(db.get_user_by_username(name)["id"])
    users = [db.create_user(name, f"{name}@example.com", hash_password("test1234"), name)
             for name in names]
    try:
        for version in range(5):
            info = make_model_info(
                "categorizer", 0, 10, f"rev-{version}", {"f1": .9},
                pipeline_version="pipeline-1", dataset_revision=f"data-{version}")
            persisted = persist_model(info, users[0], f"model-{version}".encode())
            assert persisted.dataset_revision == f"data-{version}"
            if version == 0:
                db.activate_ml_model(users[0], "categorizer", 1, "initial promotion")
        db.activate_ml_model(users[0], "categorizer", 1, "rollback to known-good")
        rows = db.list_ml_models(users[0], "categorizer")
        assert [row.version for row in rows] == [1, 2, 3, 4, 5]
        assert db.get_active_ml_model(users[0], "categorizer").promotion_reason == "rollback to known-good"
        assert db.get_active_ml_model(users[0], "categorizer").pipeline_version == "pipeline-1"
        assert db.list_ml_models(users[1], "categorizer") == []
        assert all(row.artifact_sha256 for row in rows)
        extra = make_model_info("categorizer", 0, 10, "rev-extra", {"f1": .9})
        persist_model(extra, users[0], b"model-extra")
        assert not artifact_path(users[0], "categorizer", 2).exists()
        assert artifact_path(users[0], "categorizer", 1).exists()
    finally:
        for user in users:
            db.delete_user_account(user)


def test_persist_failure_removes_written_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    info = make_model_info("failed_persist", 0, 1, "fp", {"f1": .9})
    monkeypatch.setattr("ml.registry.register_model", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("no db")))
    with pytest.raises(RuntimeError, match="no db"):
        persist_model(info, 7, b"artifact")
    assert not artifact_path(7, "failed_persist", 1).exists()


def test_publication_late_failure_removes_canonical_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    real_unlink = os.unlink
    failed = False

    def fail_temporary_unlink(path, *args, **kwargs):
        nonlocal failed
        if not failed and Path(path).name.startswith(".v1.bin."):
            failed = True
            raise OSError("late publication failure")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr("ml.artifacts.os.unlink", fail_temporary_unlink)
    with pytest.raises(OSError, match="late publication failure"):
        write_artifact(7, "late_failure", 1, b"artifact")
    assert not artifact_path(7, "late_failure", 1).exists()


def test_concurrent_persistence_publishes_distinct_versions(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    db.init_db()
    username = "artifact_concurrent"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user = db.create_user(username, f"{username}@example.com", hash_password("test1234"), username)
    try:
        errors = []
        def persist(index):
            try:
                persist_model(make_model_info("categorizer", 0, 1, str(index), {"f1": .9}),
                              user, f"model-{index}".encode())
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=persist, args=(index,)) for index in range(1, 5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors
        assert sorted(model.version for model in db.list_ml_models(user, "categorizer")) == [1, 2, 3, 4]
        assert all(artifact_path(user, "categorizer", version).exists() for version in range(1, 5))
    finally:
        db.delete_user_account(user)


def test_direct_concurrent_first_use_writes_are_safe(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    barrier = threading.Barrier(8)
    errors = []

    def write(index):
        try:
            barrier.wait()
            write_artifact(7, "categorizer", index, f"model-{index}".encode())
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=write, args=(index,)) for index in range(1, 9)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert all(artifact_path(7, "categorizer", index).exists()
               for index in range(1, 9))


def test_real_commit_failure_rolls_back_and_cleans_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    db.init_db()
    username = "artifact_commit_failure"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user = db.create_user(username, f"{username}@example.com", hash_password("test1234"), username)
    # Raise from the actual session transaction after SQL has been attempted.
    from sqlalchemy import event
    factory = db._get_session_factory()
    listener_installed = True
    def fail_commit(session):
        raise RuntimeError("commit rejected")
    event.listen(factory.class_, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="commit rejected"):
            persist_model(make_model_info("categorizer", 0, 1, "fp", {"f1": .9}), user, b"artifact")
        event.remove(factory.class_, "before_commit", fail_commit)
        listener_installed = False
        assert db.list_ml_models(user, "categorizer") == []
        assert not artifact_path(user, "categorizer", 1).exists()
    finally:
        if listener_installed:
            event.remove(factory.class_, "before_commit", fail_commit)
        db.delete_user_account(user)


def test_account_deletion_removes_only_that_users_artifacts(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    db.init_db()
    names = ("artifact_delete_a", "artifact_delete_b")
    for name in names:
        if db.username_exists(name):
            db.delete_user_account(db.get_user_by_username(name)["id"])
    users = [db.create_user(name, f"{name}@example.com", hash_password("test1234"), name)
             for name in names]
    try:
        persist_model(make_model_info("categorizer", 0, 1, "delete-a", {"f1": .9}), users[0], b"a")
        persist_model(make_model_info("categorizer", 0, 1, "delete-b", {"f1": .9}), users[1], b"b")
        own = artifact_path(users[0], "categorizer", 1)
        other = artifact_path(users[1], "categorizer", 1)
        db.delete_user_account(users[0])
        assert not own.exists()
        assert other.exists()
    finally:
        db.delete_user_account(users[1])


def test_symlinked_parent_is_rejected_when_supported(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    target = tmp_path / "real"
    target.mkdir()
    parent = tmp_path / "models" / "7"
    parent.parent.mkdir()
    try:
        parent.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks unavailable")
    # Windows rejects the reparse point; POSIX open() refuses to follow the link.
    with pytest.raises((ValueError, NotADirectoryError),
                       match="(symlink|reparse|Not a directory)"):
        write_artifact(7, "categorizer", 1, b"model")
    assert not any(target.iterdir())


def test_final_file_symlink_is_rejected_when_supported(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    path, digest = write_artifact(7, "categorizer", 1, b"model")
    path = Path(path)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"model")
    path.unlink()
    try:
        path.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("file symlinks unavailable")
    with pytest.raises(ValueError, match="(symlink|reparse)"):
        load_verified(path, digest)


def test_account_deletion_removes_orphaned_canonical_artifacts(monkeypatch, tmp_path):
    monkeypatch.setattr("ml.artifacts.model_dir", lambda: tmp_path / "models")
    db.init_db()
    username = "artifact_orphan"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user = db.create_user(username, f"{username}@example.com", hash_password("test1234"), username)
    orphan = artifact_path(user, "categorizer", 99)
    write_artifact(user, "categorizer", 1, b"registered")
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"orphan")
    try:
        db.delete_user_account(user)
        assert not orphan.exists()
    finally:
        if db.get_user_by_username(username):
            db.delete_user_account(user)


def test_in_memory_activation_keeps_promotion_reason():
    clear_registry()
    info = make_model_info("memory_model", 1, 1, "fp", {"f1": .9})
    register_model(info)
    assert activate_model("memory_model", 1, promotion_reason="manual review").promotion_reason == "manual review"
    clear_registry()
