"""Read-only bundled resources and per-user writable application state."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path


def resource_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def state_dir() -> Path:
    configured = os.environ.get("EXPENSE_TRACKER_DATA_DIR")
    if configured:
        return Path(configured)
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ExpenseTracker"
    return resource_dir() / "data"


def model_dir() -> Path:
    return state_dir() / "models"


@contextmanager
def file_lock(lock_path):
    """Hold an OS lock; the operating system releases it after a crash."""
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    with open(lock_path, "a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            if not os.path.getsize(lock_path):
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    import time
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
