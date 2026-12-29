"""Small, filesystem-only helpers for ML model artifacts."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path

from app_paths import model_dir

_MODEL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
logger = logging.getLogger(__name__)


def validate_ml_identity(user_id: int, name: str, version: int, *, allow_zero=False) -> None:
    if (isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0
            or not isinstance(name, str) or name in {".", ".."} or not _MODEL_NAME.fullmatch(name)
            or isinstance(version, bool) or not isinstance(version, int)
            or (version < 0 if allow_zero else version <= 0)):
        raise ValueError("invalid ML identity")


def validate_artifact_metadata(path, digest) -> None:
    if (path is None) != (digest is None):
        raise ValueError("artifact metadata must include both path and sha256")
    if path is not None:
        if not isinstance(path, (str, os.PathLike)) or not os.fspath(path):
            raise ValueError("invalid artifact path")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError("invalid artifact hash")


def canonical_artifact_path(path, user_id: int, name: str, version: int) -> Path:
    """Validate and return the one canonical path for an artifact identity."""
    validate_ml_identity(user_id, name, version)
    raw = os.fspath(path)
    raw_parts = raw.replace(os.altsep, os.sep).split(os.sep) if os.altsep else raw.split(os.sep)
    if any(part in {".", ".."} for part in raw_parts):
        raise ValueError("artifact path is not canonical for this model")
    expected = artifact_path(user_id, name, version)
    if os.path.normcase(os.path.abspath(raw)) != os.path.normcase(os.path.abspath(os.fspath(expected))):
        raise ValueError("artifact path is not canonical for this model")
    _reject_symlinked_parents(expected)
    _reject_windows_reparse(expected)
    if os.path.islink(expected):
        raise ValueError("symlink artifact is not accepted")
    return expected


def artifact_path(user_id: int, name: str, version: int) -> Path:
    """Return the application-data path for one user's model version."""
    validate_ml_identity(user_id, name, version)
    return model_dir() / str(user_id) / str(name) / f"v{version}.bin"


def _reject_symlinked_parents(path: Path) -> None:
    """Retained for database validation; safe reads use descriptor opens."""
    root = Path(model_dir()).absolute()
    path = path.absolute()
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError("artifact path is outside the model directory") from exc
    current = root
    if current.is_symlink():
        raise ValueError("symlink artifact directory is not accepted")
    for part in relative.parts[:-1]:
        current /= part
        if current.is_symlink():
            raise ValueError("symlink artifact directory is not accepted")


def _is_reparse(path: Path) -> bool:
    if os.name != "nt":
        return path.is_symlink()
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)
    except FileNotFoundError:
        return False


def _reject_windows_reparse(path: Path) -> None:
    root = Path(model_dir()).absolute()
    try:
        relative = path.absolute().relative_to(root)
    except ValueError as exc:
        raise ValueError("artifact path is outside the model directory") from exc
    current = root
    while True:
        if current.exists() and _is_reparse(current):
            raise ValueError("reparse artifact path is not accepted")
        if current.parent == current:
            break
        current = current.parent
    current = root
    for part in (".", *relative.parts):
        current = current / part
        if _is_reparse(current):
            raise ValueError("reparse artifact path is not accepted")


def _mkdir_windows_checked(path: Path) -> None:
    path = path.absolute()
    root = Path(model_dir()).absolute()
    root.parent.mkdir(parents=True, exist_ok=True)
    current = root
    for part in (".", *path.relative_to(root).parts):
        if part != ".":
            current /= part
        _reject_windows_reparse(current)
        try:
            current.mkdir()
        except FileExistsError:
            pass
        _reject_windows_reparse(current)


def _directory_flags():
    return os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _open_model_root(*, create: bool):
    root = Path(model_dir()).absolute()
    parts = root.parts
    fd = os.open(parts[0] or os.sep, _directory_flags())
    try:
        for part in parts[1:]:
            try:
                child = os.open(part, _directory_flags(), dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, _directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except Exception:
        os.close(fd)
        raise


def _open_model_subdir(user_id: int, name: str, *, create: bool):
    """Open the canonical model directory without following POSIX symlinks."""
    root = Path(model_dir()).absolute()
    if os.name == "nt":
        _reject_windows_reparse(root)
        _mkdir_windows_checked(root)
        _reject_windows_reparse(root)
        path = root / str(user_id) / name
        if create:
            _mkdir_windows_checked(path)
        _reject_windows_reparse(path)
        return None, path

    fd = _open_model_root(create=create)
    try:
        for part in (str(user_id), name):
            try:
                child = os.open(part, _directory_flags(), dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, _directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        return fd, None
    except Exception:
        os.close(fd)
        raise


def _safe_unlink(user_id: int, name: str, version: int) -> None:
    target = artifact_path(user_id, name, version)
    if os.name == "nt":
        _reject_windows_reparse(target.parent)
        if _is_reparse(target):
            logger.warning("skipping deletion of reparse-point ML artifact for user %s model %s v%s",
                           user_id, name, version)
            return
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        _reject_windows_reparse(target.parent)
        return
    try:
        fd, _ = _open_model_subdir(user_id, name, create=False)
    except FileNotFoundError:
        return
    try:
        try:
            os.unlink(target.name, dir_fd=fd)
        except FileNotFoundError:
            pass
    finally:
        os.close(fd)


def remove_artifact(user_id: int, name: str, version: int) -> None:
    """Remove only the canonical artifact for this identity."""
    _safe_unlink(user_id, name, version)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    path = Path(path)
    digest = hashlib.sha256()
    if os.name == "nt":
        try:
            _reject_windows_reparse(path)
        except ValueError:
            if _is_reparse(path):
                raise ValueError("reparse artifact path is not accepted")
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    file_fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        with os.fdopen(file_fd, "rb") as stream:
            file_fd = None
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    finally:
        if file_fd is not None:
            os.close(file_fd)
    return digest.hexdigest()


def write_artifact(user_id: int, name: str, version: int, data: bytes) -> tuple[str, str]:
    """Atomically write bytes and return ``(path, sha256)``."""
    if not isinstance(data, bytes):
        raise TypeError("artifact data must be bytes")
    target = artifact_path(user_id, name, version)
    directory_fd, directory = _open_model_subdir(user_id, name, create=True)
    temporary = None
    file_fd = None
    published = False
    try:
        if directory_fd is None:
            fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=directory)
        else:
            temporary = f".{target.name}.{uuid.uuid4().hex}"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600,
                         dir_fd=directory_fd)
        file_fd = fd
        stream = os.fdopen(file_fd, "wb")
        file_fd = None
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # A hard-link publication is atomic and create-only on both platforms.
        # It cannot replace a version published by another process.
        if directory_fd is None:
            _reject_windows_reparse(Path(model_dir()).absolute())
            _reject_windows_reparse(target.parent)
            _reject_windows_reparse(target)
            link_args = {}
            if os.link in getattr(os, "supports_follow_symlinks", set()):
                link_args["follow_symlinks"] = False
            os.link(temporary, target, **link_args)
            published = True
            _reject_windows_reparse(target)
            os.unlink(temporary)
            _reject_windows_reparse(Path(model_dir()).absolute())
            _reject_windows_reparse(target.parent)
        else:
            link_args = {"src_dir_fd": directory_fd, "dst_dir_fd": directory_fd}
            if os.link in getattr(os, "supports_follow_symlinks", set()):
                link_args["follow_symlinks"] = False
            os.link(temporary, target.name, **link_args)
            published = True
            os.unlink(temporary, dir_fd=directory_fd)
        if directory_fd is not None:
            os.close(directory_fd)
            directory_fd = None
    except Exception:
        if file_fd is not None:
            try:
                os.close(file_fd)
            except OSError as cleanup_error:
                logger.warning("could not close temporary ML artifact for user %s model %s v%s "
                               "after write failure: %s", user_id, name, version, cleanup_error)
        try:
            if temporary is not None and directory_fd is None:
                os.unlink(temporary)
            elif temporary is not None:
                os.unlink(temporary, dir_fd=directory_fd)
        except OSError as cleanup_error:
            logger.warning("could not remove temporary ML artifact %s for user %s model %s v%s "
                           "after write failure: %s", temporary, user_id, name, version,
                           cleanup_error)
        if published:
            try:
                _safe_unlink(user_id, name, version)
            except (OSError, ValueError):
                logger.warning("could not remove canonical ML artifact for user %s model %s v%s "
                               "after write failure", user_id, name, version, exc_info=True)
        if directory_fd is not None:
            try:
                os.close(directory_fd)
            except OSError as cleanup_error:
                logger.warning("could not close ML artifact directory for user %s model %s v%s: %s",
                               user_id, name, version, cleanup_error)
        raise
    return str(target), sha256_bytes(data)


def load_verified(path: str | os.PathLike[str], expected_sha256: str) -> bytes:
    """Load an artifact only when it exists and matches its recorded hash."""
    path = Path(path)
    if not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256):
        raise ValueError("invalid artifact hash")
    if any(part in {".", ".."} for part in path.parts):
        raise ValueError("artifact path is outside the model directory")
    try:
        relative = path.absolute().relative_to(Path(model_dir()).absolute())
        if len(relative.parts) != 3 or not re.fullmatch(r"[1-9][0-9]*", relative.parts[0]) \
                or not _MODEL_NAME.fullmatch(relative.parts[1]) \
                or not re.fullmatch(r"v[1-9][0-9]*\.bin", relative.parts[2]):
            raise ValueError("artifact path is outside the model directory")
        validate_ml_identity(int(relative.parts[0]), relative.parts[1],
                            int(relative.parts[2][1:-4]))
    except ValueError as exc:
        if not path.exists():
            raise FileNotFoundError(path) from exc
        raise ValueError("artifact path is outside the model directory") from exc
    if os.name == "nt":
        _reject_windows_reparse(Path(model_dir()).absolute())
        _reject_windows_reparse(path)
        data = path.read_bytes()
        _reject_windows_reparse(path)
    else:
        fd = None
        try:
            fd, _ = _open_model_subdir(int(relative.parts[0]), relative.parts[1], create=False)
            file_fd = os.open(path.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=fd)
        except (FileNotFoundError, NotADirectoryError) as exc:
            if fd is not None:
                os.close(fd)
            raise FileNotFoundError(path) from exc
        except OSError as exc:
            if fd is not None:
                os.close(fd)
            if getattr(exc, "errno", None) == getattr(os, "ELOOP", 40):
                raise ValueError("symlink artifacts are not accepted") from exc
            raise
        stream = None
        try:
            stream = os.fdopen(file_fd, "rb")
            file_fd = None
            with stream:
                data = stream.read()
        finally:
            if file_fd is not None:
                os.close(file_fd)
            os.close(fd)
    if sha256_bytes(data) != expected_sha256:
        raise ValueError(f"artifact hash mismatch: {path}")
    return data


hash_artifact = sha256_file
load_artifact = load_verified


def remove_user_artifacts(user_id: int) -> None:
    """Remove discoverable canonical artifacts belonging only to ``user_id``."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("invalid artifact user id")
    from ml.registry import _PERSIST_LOCK, _persist_guard
    with _PERSIST_LOCK, _persist_guard():
        _remove_user_artifacts(user_id)


def _remove_user_artifacts(user_id: int) -> None:
    root = Path(model_dir()).absolute()
    if os.name == "nt":
        user_dir = root / str(user_id)
        if not user_dir.exists():
            return
        try:
            _reject_windows_reparse(user_dir)
            entries = list(user_dir.iterdir())
        except (OSError, ValueError) as exc:
            logger.warning("could not inspect ML artifacts for user %s: %s", user_id, exc)
            return
        for model_dir_path in entries:
            if not _MODEL_NAME.fullmatch(model_dir_path.name):
                continue
            try:
                _reject_windows_reparse(model_dir_path)
                paths = list(model_dir_path.iterdir())
            except (OSError, ValueError) as exc:
                logger.warning("could not inspect ML artifacts for user %s model %s: %s",
                               user_id, model_dir_path.name, exc)
                continue
            for path in paths:
                if re.fullmatch(r"v[1-9][0-9]*\.bin", path.name):
                    try:
                        _safe_unlink(user_id, model_dir_path.name, int(path.stem[1:]))
                    except (OSError, ValueError) as exc:
                        logger.warning("could not remove ML artifact for user %s model %s v%s: %s",
                                       user_id, model_dir_path.name, path.stem[1:], exc)
                        continue
        return
    try:
        root_fd = _open_model_root(create=False)
    except (FileNotFoundError, NotADirectoryError):
        return
    try:
        try:
            user_fd = os.open(str(user_id), _directory_flags(), dir_fd=root_fd)
        except (FileNotFoundError, NotADirectoryError):
            return
        try:
            names = os.listdir(user_fd)
        except OSError as exc:
            logger.warning("could not inspect ML artifacts for user %s: %s", user_id, exc)
            names = ()
        try:
            for name in names:
                if not _MODEL_NAME.fullmatch(name):
                    continue
                model_fd = None
                try:
                    model_fd = os.open(name, _directory_flags(), dir_fd=user_fd)
                    try:
                        filenames = os.listdir(model_fd)
                        for filename in filenames:
                            match = re.fullmatch(r"v([1-9][0-9]*)\.bin", filename)
                            if match:
                                try:
                                    os.unlink(filename, dir_fd=model_fd)
                                except (OSError, ValueError) as exc:
                                    logger.warning("could not remove ML artifact for user %s model %s v%s: %s",
                                                   user_id, name, match.group(1), exc)
                    except (OSError, ValueError) as exc:
                        logger.warning("could not inspect ML artifacts for user %s model %s: %s",
                                       user_id, name, exc)
                except (OSError, ValueError) as exc:
                    logger.warning("could not inspect ML artifacts for user %s model %s: %s",
                                   user_id, name, exc)
                finally:
                    if model_fd is not None:
                        try:
                            os.close(model_fd)
                        except OSError as close_error:
                            logger.warning("could not close ML artifact directory for user %s model %s: %s",
                                           user_id, name, close_error)
        finally:
            try:
                os.close(user_fd)
            except OSError as close_error:
                logger.warning("could not close ML artifact user directory for user %s: %s",
                               user_id, close_error)
    finally:
        os.close(root_fd)

