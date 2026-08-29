"""Safe Windows launcher for Expense Tracker."""
import ctypes
import filecmp
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
from ctypes import wintypes

APP_PORT = int(os.environ.get("STREAMLIT_SERVER_PORT", 8501))
APP_URL = f"http://localhost:{APP_PORT}"
API_PORT = 8502
API_PROTOCOL_VERSION = 3
LAUNCHER_VERSION = "1.2.1"
INSTANCE_MUTEX_NAME = "Local\\ExpenseTrackerLauncher"
INSTANCE_METADATA = "launcher-instance.json"
HEALTH_TIMEOUT = 90
_mutex_handle = None
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


def _state_dir() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ExpenseTracker")


def _instance_metadata_path() -> str:
    return os.path.join(_state_dir(), INSTANCE_METADATA)


def _valid_port(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _valid_metadata(value) -> dict | None:
    if not isinstance(value, dict) or set(value) != {"pid", "version", "ports"}:
        return None
    if not isinstance(value["pid"], int) or value["pid"] < 0:
        return None
    if not isinstance(value["version"], str) or not _VERSION.fullmatch(value["version"]):
        return None
    ports = value["ports"]
    if not isinstance(ports, dict) or set(ports) - {"streamlit", "api"}:
        return None
    if not _valid_port(ports.get("streamlit")):
        return None
    if "api" in ports and not _valid_port(ports["api"]):
        return None
    if len(set(ports.values())) != len(ports):
        return None
    return value


def _read_instance_metadata() -> dict | None:
    try:
        with open(_instance_metadata_path(), encoding="utf-8") as stream:
            return _valid_metadata(json.load(stream))
    except (OSError, ValueError, TypeError):
        return None


def _write_instance_metadata(ports: dict, version: str = LAUNCHER_VERSION) -> None:
    record = {"pid": os.getpid(), "version": version, "ports": ports}
    if _valid_metadata(record) is None:
        raise ValueError("Invalid launcher metadata")
    directory = _state_dir()
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="launcher-", suffix=".json", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, _instance_metadata_path())
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _remove_stale_metadata() -> None:
    try:
        os.remove(_instance_metadata_path())
    except OSError:
        pass


def _create_mutex(name: str):
    if os.name != "nt":
        return object(), False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.GetLastError.restype = wintypes.DWORD
    handle = kernel32.CreateMutexW(None, True, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle, kernel32.GetLastError() == 183


def _release_mutex(handle, owned: bool = False) -> None:
    if not handle or os.name != "nt":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if owned:
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex(handle)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle(handle)


def _acquire_instance_guard(ports: dict, *, version: str = LAUNCHER_VERSION, create_mutex=None) -> bool:
    global _mutex_handle
    if _valid_metadata({"pid": 0, "version": version, "ports": ports}) is None:
        raise ValueError("Invalid launcher metadata")
    handle, exists = (create_mutex or _create_mutex)(INSTANCE_MUTEX_NAME)
    if exists:
        _release_mutex(handle)
        record = _read_instance_metadata()
        if record is None:
            raise RuntimeError("Expense Tracker is active but its metadata is missing or invalid")
        if record["version"] != version:
            raise RuntimeError(f"Expense Tracker version {record['version']} is already active; close it before starting {version}")
        if set(record["ports"]) != set(ports):
            raise RuntimeError("Expense Tracker is active but its services do not match the current project")
        if not _server_healthy(record["ports"]["streamlit"]):
            raise RuntimeError("Expense Tracker is active but its Streamlit service is unhealthy")
        if "api" in record["ports"] and not _api_healthy(record["ports"]["api"]):
            raise RuntimeError("Expense Tracker is active but its API service is unhealthy")
        webbrowser.open(f"http://localhost:{record['ports']['streamlit']}")
        return False
    try:
        if any(not _port_available(port) for port in ports.values()):
            raise RuntimeError("A required service port is already occupied")
        occupied = _server_healthy(ports["streamlit"]) or ("api" in ports and _api_healthy(ports["api"]))
    except Exception:
        _release_mutex(handle, owned=True)
        _remove_stale_metadata()
        raise
    if occupied:
        _release_mutex(handle, owned=True)
        _remove_stale_metadata()
        raise RuntimeError("Cannot safely start: a target Expense Tracker endpoint is already healthy")
    try:
        _write_instance_metadata(ports, version)
    except Exception:
        _release_mutex(handle, owned=True)
        _remove_stale_metadata()
        raise
    _mutex_handle = handle
    return True


def _release_instance_guard() -> None:
    global _mutex_handle
    handle, _mutex_handle = _mutex_handle, None
    _release_mutex(handle, owned=True)


def _wait_for_health(check, port: int, timeout: float = HEALTH_TIMEOUT, interval: float = 0.5, children=()) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(child.poll() is not None for child in children):
            raise RuntimeError(f"Service on port {port} exited before becoming healthy")
        if check(port):
            return
        time.sleep(interval)
    raise TimeoutError(f"Service on port {port} did not become healthy within {timeout:g} seconds")


def _port_available(port: int) -> bool:
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def _start_services(project: str, state: str, *, ports: dict | None = None) -> list:
    ports = ports or {"streamlit": APP_PORT, "api": API_PORT}
    if any(not _port_available(port) for port in ports.values()):
        raise RuntimeError("A required service port is already occupied")
    env = dict(os.environ, EXPENSE_TRACKER_DATA_DIR=state, EXPENSE_TRACKER_STREAMLIT_PORT=str(ports["streamlit"]), EXPENSE_TRACKER_API_PORT=str(ports.get("api", API_PORT)))
    children = []
    try:
        children.append(subprocess.Popen(_mode_command("--streamlit"), cwd=project, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        if "api" in ports and os.path.isfile(os.path.join(project, "api.py")):
            children.append(subprocess.Popen(_mode_command("--api"), cwd=project, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    except Exception:
        _cleanup_children(children)
        raise
    return children


def _supervise_children(children: list, *, wait: bool = True) -> None:
    while wait and children and all(child.poll() is None for child in children):
        time.sleep(1)


def _cleanup_children(children: list) -> None:
    for child in children:
        try:
            if child.poll() is None:
                child.terminate()
        except Exception:
            pass
    for child in children:
        try:
            child.wait(timeout=5)
        except Exception:
            try:
                child.kill()
            except Exception:
                pass
            else:
                try:
                    child.wait(timeout=5)
                except Exception:
                    pass


def _ini_path() -> str:
    side_by_side = os.path.join(os.path.dirname(sys.executable), "ExpenseTracker.ini")
    try:
        probe = side_by_side + ".test"
        with open(probe, "w") as stream:
            stream.write("")
        os.remove(probe)
        return side_by_side
    except OSError:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ExpenseTracker", "ExpenseTracker.ini")


def _saved_project() -> str | None:
    try:
        with open(_ini_path(), encoding="utf-8", errors="replace") as stream:
            path = stream.read().strip()
        return path if path and os.path.isfile(os.path.join(path, "app.py")) else None
    except Exception:
        return None


def _save_project(path: str) -> None:
    try:
        ini = _ini_path(); os.makedirs(os.path.dirname(ini), exist_ok=True)
        with open(ini, "w", encoding="utf-8") as stream:
            stream.write(path)
    except OSError:
        pass


def _project_dir() -> str:
    saved = _saved_project()
    candidates = [getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), os.path.dirname(os.path.abspath(__file__)), os.getcwd()]
    if saved:
        candidates.insert(0, saved)
    return next((path for path in candidates if os.path.isfile(os.path.join(path, "app.py"))), candidates[0])


def _ask_for_project() -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
        path = filedialog.askdirectory(title="Select the Expense Tracker project folder (the one containing app.py)")
        root.destroy()
        return path or None
    except Exception:
        return None


def _copy_tree_verified(source: str, destination: str) -> None:
    for root, _, files in os.walk(source):
        target = os.path.join(destination, os.path.relpath(root, source)); os.makedirs(target, exist_ok=True)
        for name in files:
            src, dst = os.path.join(root, name), os.path.join(target, name)
            if not os.path.exists(dst): shutil.copy2(src, dst)
            if not filecmp.cmp(src, dst, shallow=False): raise OSError(f"Could not verify migrated file: {name}")


def _prepare_state(project_dir: str) -> str:
    state = _state_dir()
    if os.path.isdir(state) and os.listdir(state): return state
    os.makedirs(state, exist_ok=True)
    for legacy in (os.path.join(project_dir, "data"), os.path.join(os.path.dirname(sys.executable), "data")):
        if os.path.isdir(legacy): _copy_tree_verified(legacy, state); break
    return state


def _mode_command(mode: str) -> list[str]:
    return [sys.executable, mode] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__), mode]


def _run_streamlit() -> None:
    from streamlit.web.cli import main as streamlit_main
    port = os.environ.get("EXPENSE_TRACKER_STREAMLIT_PORT", str(APP_PORT))
    sys.argv = [sys.argv[0], "run", os.path.join(_project_dir(), "app.py"), "--server.address", "0.0.0.0", "--server.port", port, "--server.headless", "true", "--global.developmentMode", "false"]
    streamlit_main()


def _windowed_api_log_config() -> dict:
    log_file = os.path.join(_state_dir(), "api.log"); os.makedirs(os.path.dirname(log_file), exist_ok=True)
    return {"version": 1, "disable_existing_loggers": False, "formatters": {"default": {"format": "%(asctime)s %(levelname)s %(message)s"}}, "handlers": {"file": {"class": "logging.handlers.RotatingFileHandler", "formatter": "default", "filename": log_file, "maxBytes": 5 * 1024 * 1024, "backupCount": 2, "encoding": "utf-8"}}, "loggers": {"uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False}, "uvicorn.error": {"level": "INFO"}, "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": False}}}


def _run_api() -> None:
    import uvicorn
    from api import app
    kwargs = {"host": "0.0.0.0", "port": int(os.environ.get("EXPENSE_TRACKER_API_PORT", API_PORT))}
    if os.environ.get("EXPENSE_TRACKER_TLS") == "1":
        from make_cert import ensure_cert
        cert, key = ensure_cert()
        kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    if sys.stdout is None or sys.stderr is None: kwargs["log_config"] = _windowed_api_log_config()
    uvicorn.run(app, **kwargs)


def _ocr_smoke_check() -> None:
    import onnxruntime  # noqa: F401
    from ingestion.receipt.rapidocr_engine import _get_rapid_engine
    if _get_rapid_engine() is None: raise RuntimeError("RapidOCR engine failed to initialize")


def _smoke_check() -> None:
    import streamlit  # noqa: F401
    import sqlcipher3  # noqa: F401
    from notifications import _build_email_message
    _build_email_message("smoke@example.com", "smoke@example.com", "Smoke", "<p>OK</p>")
    project = _project_dir()
    if not os.path.isfile(os.path.join(project, "app.py")): raise RuntimeError("Packaged app.py is missing")
    ports = {"streamlit": _free_local_port()}
    if os.path.isfile(os.path.join(project, "api.py")):
        ports["api"] = _free_local_port()
        while ports["api"] == ports["streamlit"]: ports["api"] = _free_local_port()
    children = []
    try:
        children = _start_services(project, _prepare_state(project), ports=ports)
        _wait_for_health(_server_healthy, ports["streamlit"], children=children[:1])
        if len(children) > 1: _wait_for_health(_api_healthy, ports["api"], children=children[1:])
        _ocr_smoke_check()
    finally:
        _cleanup_children(children)


def _free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0)); return sock.getsockname()[1]


def _server_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=2) as response: return response.status == 200
    except Exception: return False


def _api_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            health = json.load(response)
            return (response.status == 200 and health.get("status") == "ok" and
                    health.get("protocol_version") == API_PROTOCOL_VERSION)
    except Exception: return False


def _fail(message: str) -> None:
    try: ctypes.windll.user32.MessageBoxW(0, message, "Expense Tracker", 0x10)
    except Exception: print(message)
    raise SystemExit(1)


def main(*, supervise: bool = True) -> None:
    if len(sys.argv) == 2 and sys.argv[1] == "--streamlit": _run_streamlit(); return
    if len(sys.argv) == 2 and sys.argv[1] == "--api": _run_api(); return
    if len(sys.argv) == 2 and sys.argv[1] == "--smoke": _smoke_check(); return
    if len(sys.argv) == 2 and sys.argv[1] == "--ocr-smoke": _ocr_smoke_check(); return
    project = _project_dir()
    if not os.path.isfile(os.path.join(project, "app.py")):
        chosen = _ask_for_project()
        if chosen and os.path.isfile(os.path.join(chosen, "app.py")): project = chosen; _save_project(chosen)
        else: _fail("Could not find app.py.\n\nSelect the Expense Tracker project folder (the one containing app.py) in the dialog.")
    children = []
    try:
        ports = {"streamlit": APP_PORT}
        if os.path.isfile(os.path.join(project, "api.py")): ports["api"] = API_PORT
        if not _acquire_instance_guard(ports): return
        children = _start_services(project, _prepare_state(project), ports=ports)
        _wait_for_health(_server_healthy, APP_PORT, children=children[:1])
        if len(children) > 1: _wait_for_health(_api_healthy, API_PORT, children=children[1:])
        webbrowser.open(APP_URL); _supervise_children(children, wait=supervise)
    except Exception as exc: _fail(str(exc))
    finally:
        _cleanup_children(children); _release_instance_guard()


if __name__ == "__main__": main()
