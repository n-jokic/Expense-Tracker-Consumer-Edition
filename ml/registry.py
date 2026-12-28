"""
ml/registry.py — ML registry (Phase 4 M1): ModelInfo + no silent activation.

Every fitted model must expose ModelInfo before it can be activated.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class ModelInfo:
    """Immutable record for one trained model version."""
    name: str
    version: int
    trained_rows: int
    trained_at: datetime
    dataset_fingerprint: str
    metrics: dict[str, float] = field(default_factory=dict)
    artifact_path: str | None = None
    artifact_sha256: str | None = None
    pipeline_version: str | None = None
    dataset_revision: str | None = None
    promotion_reason: str | None = None
    revision: int = 0


# ── In-memory registry (for tests; no DB required) ─────────────────────────

_registry: list[ModelInfo] = []
_active: dict[str, ModelInfo] = {}


def _validated_artifact_metadata(info: ModelInfo) -> None:
    """An artifact is either fully described (path + sha256) or absent."""
    if (info.artifact_path is None) != (info.artifact_sha256 is None):
        raise ValueError("artifact metadata must include both path and sha256")


def register_model(info: ModelInfo, user_id: int | None = None,
                   training_rows: list | None = None) -> ModelInfo:
    """Record a trained model. Does not activate it."""
    if not isinstance(info, ModelInfo):
        raise TypeError("info must be ModelInfo")
    if not info.metrics:
        raise ValueError("metrics must be non-empty — no silent activation without evaluation")
    _validated_artifact_metadata(info)
    if user_id is not None:
        from db import save_ml_model
        return save_ml_model(user_id, info, training_rows)
    _registry.append(info)
    return info


def get_registered(name: str | None = None, user_id: int | None = None) -> list[ModelInfo]:
    if user_id is not None:
        from db import list_ml_models
        return list_ml_models(user_id, name)
    if name is None:
        return list(_registry)
    return [m for m in _registry if m.name == name]


def clear_registry() -> None:
    _registry.clear()
    _active.clear()


def activate_model(name: str, version: int, user_id: int | None = None,
                   promotion_reason: str | None = None) -> ModelInfo:
    """Activate a registered model by name+version. Requires metrics."""
    if user_id is not None:
        from db import activate_ml_model
        return activate_ml_model(user_id, name, version, promotion_reason)
    for m in _registry:
        if m.name == name and m.version == version:
            if not m.metrics:
                raise ValueError(f"model {name} v{version} has no metrics — cannot activate")
            _validated_artifact_metadata(m)
            if m.artifact_path is not None:
                from ml.artifacts import load_verified
                load_verified(m.artifact_path, m.artifact_sha256)
            activated = replace(m, promotion_reason=promotion_reason) if promotion_reason else m
            _active[name] = activated
            return activated
    raise KeyError(f"model {name} v{version} not found")


def get_active(name: str, user_id: int | None = None) -> ModelInfo | None:
    if user_id is not None:
        from db import get_active_ml_model
        return get_active_ml_model(user_id, name)
    return _active.get(name)


def make_model_info(
    name: str,
    version: int,
    trained_rows: int,
    dataset_fingerprint: str,
    metrics: dict[str, float],
    *,
    pipeline_version: str | None = None,
    dataset_revision: str | None = None,
    promotion_reason: str | None = None,
) -> ModelInfo:
    """Helper to build ModelInfo with UTC timestamp."""
    return ModelInfo(
        name=name,
        version=version,
        trained_rows=trained_rows,
        trained_at=datetime.now(timezone.utc),
        dataset_fingerprint=dataset_fingerprint,
        metrics=dict(metrics),
        pipeline_version=pipeline_version,
        dataset_revision=dataset_revision,
        promotion_reason=promotion_reason,
    )


def persist_model(info: ModelInfo, user_id: int, blob: bytes) -> ModelInfo:
    """Atomically persist a trained model: artifact + evaluated metadata.

    The artifact is written to its canonical location first; only if the DB
    publication (register → save_ml_model) succeeds does it remain. Any
    failure removes the freshly written artifact, so a failed persist can
    never leave a dangling orphan. Cross-process safety comes from
    _persist_guard, cross-thread safety from _PERSIST_LOCK: both are held
    across peek → write → publish so concurrent persists get distinct
    versions.
    """
    from ml import artifacts as _artifacts
    with _PERSIST_LOCK, _persist_guard():
        version = _peek_next_version(user_id, info.name)
        path, digest = _artifacts.write_artifact(user_id, info.name, version, blob)
        try:
            return register_model(
                replace(info, version=version, artifact_path=path, artifact_sha256=digest),
                user_id=user_id,
            )
        except BaseException:
            try:
                _artifacts.remove_artifact(user_id, info.name, version)
            except Exception as cleanup_error:  # pragma: no cover - defensive
                import logging
                logging.getLogger(__name__).warning(
                    "could not remove ML artifact for user %s model %s v%s after failed persist: %s",
                    user_id, info.name, version, cleanup_error)
            raise


def _peek_next_version(user_id: int, name: str) -> int:
    """Next per-user version; mirrors db.save_ml_model's assignment."""
    from db import list_ml_models
    versions = [m.version for m in list_ml_models(user_id, name)]
    return (max(versions) + 1) if versions else 1


# ── Cross-process persistence guard ─────────────────────────────────────────
# Serializes ML artifact persistence across threads AND processes via a
# lock file (models/.persist.lock). Reentrant per thread: db.py's lifecycle
# decorator nests inside persist_model.

_PERSIST_LOCK = threading.RLock()
_PERSIST_LOCK_TIMEOUT_S = 600.0
_PERSIST_DEPTH = threading.local()


def _persist_lock_path() -> Path:
    try:
        from ml import artifacts as _artifacts
        return Path(_artifacts.model_dir()) / ".persist.lock"
    except Exception:
        from app_paths import state_dir
        return Path(state_dir()) / "ml" / ".persist.lock"


@contextmanager
def _persist_guard():
    """Serialize ML artifact persistence across threads and processes."""
    depth = getattr(_PERSIST_DEPTH, "depth", 0)
    if depth > 0:
        _PERSIST_DEPTH.depth = depth + 1
        try:
            yield
        finally:
            _PERSIST_DEPTH.depth = depth
        return
    with _PERSIST_LOCK:
        path = _persist_lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + _PERSIST_LOCK_TIMEOUT_S
        f = None
        while f is None:
            try:
                f = open(path, "a+b")
                try:
                    f.seek(0)
                    if not f.read(1):
                        f.seek(0)
                        f.write(b"0")
                        f.flush()
                        f.seek(0)
                except OSError:
                    f.close()
                    f = None
                    raise
                if os.name == "nt":
                    try:
                        import msvcrt
                    except ImportError:
                        msvcrt = None
                    if msvcrt is not None:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if f is not None:
                    try:
                        f.close()
                    except OSError:
                        pass
                    f = None
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        _PERSIST_DEPTH.depth = 1
        try:
            yield
        finally:
            _PERSIST_DEPTH.depth = 0
            try:
                if os.name == "nt":
                    try:
                        import msvcrt
                    except ImportError:
                        msvcrt = None
                    if msvcrt is not None:
                        try:
                            f.seek(0)
                            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                        except OSError:
                            pass
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            finally:
                f.close()
