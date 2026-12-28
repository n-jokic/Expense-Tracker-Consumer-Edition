"""Safe Windows launcher for Expense Tracker."""
import ctypes
import filecmp
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse
import webbrowser
import threading
from ctypes import wintypes

APP_PORT = 8501
API_PORT = 8502
API_PROTOCOL_VERSION = 4
LAUNCHER_VERSION = "1.2.1"
INSTANCE_MUTEX_NAME = "Local\\ExpenseTrackerLauncher"
INSTANCE_METADATA = "launcher-instance.json"
HEALTH_TIMEOUT = 90
_mutex_handle = None
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


def _state_dir() -> str:
    configured = os.environ.get("EXPENSE_TRACKER_DATA_DIR")
    if configured:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(configured)))
    # The same folder as app_paths.state_dir: `data` next to the source files, or
    # the user folder of an installed copy.
    if not getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ExpenseTracker")


def _instance_metadata_path() -> str:
    return os.path.join(_state_dir(), INSTANCE_METADATA)


def _valid_port(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _configured_port(name: str, default: int) -> int:
    value = os.environ.get(name, str(default))
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer in the range 1..65535") from None
    if not _valid_port(port):
        raise ValueError(f"{name} must be an integer in the range 1..65535")
    return port


def _configured_ports() -> dict:
    return {"streamlit": _configured_port("STREAMLIT_SERVER_PORT", APP_PORT),
            "api": _configured_port("EXPENSE_TRACKER_API_PORT", API_PORT)}


def _tls_enabled() -> bool:
    return os.environ.get("EXPENSE_TRACKER_TLS") == "1"


def _sync_tls_enabled() -> bool:
    """HTTPS is the default of the phone sync API (as in api.py)."""
    return os.environ.get("EXPENSE_TRACKER_TLS") != "0"


def _local_url(port: int, path: str = "") -> str:
    scheme = "https" if _tls_enabled() else "http"
    return f"{scheme}://localhost:{port}{path}"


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


def _acquire_instance_guard(ports: dict, *, version: str = LAUNCHER_VERSION,
                            create_mutex=None, port_match=None,
                            health_checks=None, port_available=None,
                            foreground=None) -> bool:
    global _mutex_handle
    if _valid_metadata({"pid": 0, "version": version, "ports": ports}) is None:
        raise ValueError("Invalid launcher metadata")
    port_match = port_match or (lambda recorded: recorded == ports)
    port_available = port_available or _port_available
    health_checks = health_checks or {
        "streamlit": (_server_healthy, "Streamlit"),
        **({"api": (_api_healthy, "API")} if "api" in ports else {}),
    }
    foreground = foreground or (lambda record: webbrowser.open(
        _local_url(record["ports"]["streamlit"])))
    handle, exists = (create_mutex or _create_mutex)(INSTANCE_MUTEX_NAME)
    if exists:
        _release_mutex(handle)
        deadline = time.monotonic() + HEALTH_TIMEOUT
        last_problem = "metadata is missing or invalid"
        while True:
            record = _read_instance_metadata()
            if record is not None:
                if record["version"] != version:
                    raise RuntimeError(f"Expense Tracker version {record['version']} is already active; close it before starting {version}")
                if not port_match(record["ports"]):
                    raise RuntimeError("Expense Tracker is active but its services do not match the current project")
                unhealthy = None
                for key, (check, label) in health_checks.items():
                    try:
                        ready = key in record["ports"] and check(record["ports"][key])
                    except Exception:
                        ready = False
                    if not ready:
                        unhealthy = label
                        break
                if unhealthy is None:
                    foreground(record)
                    return False
                last_problem = f"{unhealthy} service is unhealthy"
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Expense Tracker did not become ready within {HEALTH_TIMEOUT:g} seconds; {last_problem}")
            time.sleep(0.1)
    try:
        if any(not port_available(port) for port in ports.values()):
            raise RuntimeError(
                f"A required service port is already occupied ({', '.join(map(str, ports.values()))}). "
                "Close the other Expense Tracker window or server, then start again.")
        occupied = any(check(ports[key]) for key, (check, _label) in health_checks.items()
                       if key in ports)
    except Exception:
        _release_mutex(handle, owned=True)
        _remove_stale_metadata()
        raise
    if occupied:
        _release_mutex(handle, owned=True)
        _remove_stale_metadata()
        raise RuntimeError("Cannot safely start: a target Expense Tracker endpoint is already healthy. "
                           "Close the other Expense Tracker window or server, then start again.")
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


def _foreground_existing_window(record: dict) -> bool:
    """Best-effort foregrounding for a same-version native instance."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                            wintypes.LPARAM)
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        found = []

        def visit(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == record["pid"] and user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                found.append(True)
                return False
            return True

        user32.EnumWindows(callback_type(visit), 0)
        return bool(found)
    except Exception:
        return False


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


def _start_services(project: str, state: str, *, ports: dict | None = None, isolated: bool = False) -> list:
    ports = ports or {"streamlit": APP_PORT, "api": API_PORT}
    if any(not _port_available(port) for port in ports.values()):
        raise RuntimeError("A required service port is already occupied")
    api_port = ports.get("api", API_PORT)
    env = dict(os.environ, EXPENSE_TRACKER_DATA_DIR=state,
               EXPENSE_TRACKER_STREAMLIT_PORT=str(ports["streamlit"]),
               EXPENSE_TRACKER_API_PORT=str(api_port), EXPENSE_TRACKER_SYNC_PORT=str(api_port))
    if isolated:
        env.pop("DATABASE_URL", None)
        env["DB_PATH"] = os.path.join(state, "expense_tracker.db")
        env["BACKUP_DIR"] = os.path.join(state, "backups")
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
    while wait and children:
        exited = [child for child in children if child.poll() is not None]
        if exited:
            codes = ", ".join(str(child.returncode) for child in exited)
            raise RuntimeError(f"A service exited unexpectedly after startup (exit code(s): {codes})")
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
    candidates = [getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), os.path.dirname(os.path.abspath(__file__)), os.getcwd()]
    if getattr(sys, "frozen", False):
        return candidates[0]
    saved = _saved_project()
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


def _mode_command(mode: str, *args: str) -> list[str]:
    command = [sys.executable, mode] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__), mode]
    return command + list(args)


def _run_streamlit() -> None:
    port = _configured_port("EXPENSE_TRACKER_STREAMLIT_PORT", APP_PORT)
    from streamlit.web.cli import main as streamlit_main
    sys.argv = [sys.argv[0], "run", os.path.join(_project_dir(), "app.py"),
                "--server.address", "0.0.0.0", "--server.port", str(port),
                "--server.headless", "true", "--global.developmentMode", "false"]
    if _tls_enabled():
        from make_cert import ensure_cert
        cert, key = ensure_cert()
        sys.argv.extend(["--server.sslCertFile", cert, "--server.sslKeyFile", key])
    streamlit_main()


def _windowed_api_log_config() -> dict:
    log_file = os.path.join(_state_dir(), "api.log"); os.makedirs(os.path.dirname(log_file), exist_ok=True)
    return {"version": 1, "disable_existing_loggers": False, "formatters": {"default": {"format": "%(asctime)s %(levelname)s %(message)s"}}, "handlers": {"file": {"class": "logging.handlers.RotatingFileHandler", "formatter": "default", "filename": log_file, "maxBytes": 5 * 1024 * 1024, "backupCount": 2, "encoding": "utf-8"}}, "loggers": {"uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False}, "uvicorn.error": {"level": "INFO"}, "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": False}}}


def _run_api() -> None:
    port = _configured_port("EXPENSE_TRACKER_API_PORT", API_PORT)
    import uvicorn
    from api import app
    kwargs = {"host": "0.0.0.0", "port": port}
    if _sync_tls_enabled():
        from make_cert import ensure_cert
        cert, key = ensure_cert()
        kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    if sys.stdout is None or sys.stderr is None: kwargs["log_config"] = _windowed_api_log_config()
    uvicorn.run(app, **kwargs)


def _configured_sync_port() -> int:
    name = "EXPENSE_TRACKER_API_PORT" if os.environ.get("EXPENSE_TRACKER_API_PORT") else "EXPENSE_TRACKER_SYNC_PORT"
    return _configured_port(name, API_PORT)


def _start_sync_api(project: str, state: str, port: int):
    if not os.path.isfile(os.path.join(project, "api.py")):
        raise RuntimeError("The paired-device Sync API is missing (api.py)")
    env = dict(os.environ, EXPENSE_TRACKER_DATA_DIR=state,
               EXPENSE_TRACKER_API_PORT=str(port),
               EXPENSE_TRACKER_SYNC_PORT=str(port))
    env.pop("EXPENSE_TRACKER_DESKTOP_SECRET", None)
    return subprocess.Popen(_mode_command("--api"), cwd=project, env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _desktop_application(secret: str):
    """Build the loopback API plus the packaged native-shell assets."""
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore

    ui_dir = os.path.join(_project_dir(), "desktop_ui", "dist")
    if not os.path.isfile(os.path.join(ui_dir, "index.html")):
        raise RuntimeError("Native desktop UI assets are missing (desktop_ui/dist/index.html)")
    return create_app(session_store=DesktopSessionStore(startup_secret=secret),
                      assets_root=ui_dir)


def _desktop_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            return response.status == 200 and json.load(response).get("status") == "ok"
    except Exception:
        return False


def _desktop_ready(port: int) -> bool:
    return _desktop_healthy(port)


def _native_ports_match(recorded: dict, requested: dict) -> bool:
    return (set(recorded) == {"streamlit", "api"}
            and recorded["api"] == requested["api"])


def _native_child_failure(children: list) -> RuntimeError | None:
    exited = [child for child in children if child.poll() is not None]
    if not exited:
        return None
    codes = ", ".join(str(child.returncode) for child in exited)
    return RuntimeError(
        f"A native service exited unexpectedly after startup (exit code(s): {codes})")


def _supervise_native_children(children: list, stop, closed, webview, failures: list,
                               api_thread=None) -> None:
    while not stop.wait(0.1):
        if closed.is_set():
            return
        failure = _native_child_failure(children)
        if failure is None and api_thread is not None and not api_thread.is_alive():
            failure = RuntimeError(
                "The native desktop API exited unexpectedly after startup")
        if failure is None:
            continue
        failures.append(failure)
        destroy = getattr(webview, "destroy", None)
        if destroy is not None:
            try:
                destroy()
            except Exception:
                pass
        return


def _bind_native_listener(excluded_port: int):
    while True:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            if listener.getsockname()[1] != excluded_port:
                return listener
        except Exception:
            listener.close()
            raise
        listener.close()


def _run_desktop(*, supervise: bool = True) -> None:
    try:
        import webview
    except ImportError as exc:
        raise RuntimeError("Native desktop mode requires pywebview; install it with `pip install pywebview`") from exc

    project = _project_dir()
    sync_port = _configured_sync_port()
    listener = None
    server = None
    api_thread = None
    sync_child = None
    monitor = None
    monitor_stop = None
    window_closed = None
    failures = []
    guard_acquired = False
    previous_cert_dir = os.environ.get("EXPENSE_TRACKER_CERT_DIR")
    try:
        listener = _bind_native_listener(sync_port)
        desktop_port = listener.getsockname()[1]
        ports = {"streamlit": desktop_port, "api": sync_port}
        guard_acquired = _acquire_instance_guard(
            ports,
            port_match=lambda recorded: _native_ports_match(recorded, ports),
            health_checks={
                "streamlit": (_desktop_healthy, "desktop API"),
                "api": (_api_healthy, "paired Sync API"),
            },
            port_available=lambda port: port == desktop_port or _port_available(port),
            foreground=_foreground_existing_window,
        )
        if not guard_acquired:
            return
        state = _prepare_state(project)
        secret = secrets.token_urlsafe(32)
        # This process makes the pairing QR code, the child serves the API:
        # both must use one certificate.
        os.environ["EXPENSE_TRACKER_CERT_DIR"] = os.path.join(state, "certs")
        sync_child = _start_sync_api(project, state, sync_port)
        import uvicorn
        previous_state = os.environ.get("EXPENSE_TRACKER_DATA_DIR")
        os.environ["EXPENSE_TRACKER_DATA_DIR"] = state
        try:
            application = _desktop_application(secret)
        finally:
            if previous_state is None:
                os.environ.pop("EXPENSE_TRACKER_DATA_DIR", None)
            else:
                os.environ["EXPENSE_TRACKER_DATA_DIR"] = previous_state
        server = uvicorn.Server(uvicorn.Config(
            application, host="127.0.0.1", port=desktop_port,
            log_level="error"))
        api_thread = threading.Thread(target=lambda: server.run(sockets=[listener]),
                                       name="expense-tracker-desktop-api", daemon=True)
        api_thread.start()
        _wait_for_health(_api_healthy, sync_port, children=[sync_child])
        deadline = time.monotonic() + HEALTH_TIMEOUT
        while time.monotonic() < deadline:
            failure = _native_child_failure([sync_child])
            if failure is not None:
                raise failure
            if not api_thread.is_alive():
                raise RuntimeError("Native desktop API exited before becoming healthy")
            if _desktop_ready(desktop_port):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError(f"Native desktop API did not become healthy within {HEALTH_TIMEOUT:g} seconds")
        url = f"http://127.0.0.1:{desktop_port}/#startup_secret={urllib.parse.quote(secret, safe='')}"
        webview.create_window("Expense Tracker", url, width=960, height=640,
                              min_size=(960, 640))
        # Without this, pywebview cancels every file download.
        webview.settings["ALLOW_DOWNLOADS"] = True
        if supervise:
            from services import daily_jobs
            monitor_stop = threading.Event()
            daily_jobs.start(monitor_stop)
            window_closed = threading.Event()
            monitor = threading.Thread(
                target=_supervise_native_children,
                args=(
                    [sync_child], monitor_stop, window_closed, webview, failures,
                    api_thread,
                ),
                name="expense-tracker-native-supervisor", daemon=True)
            monitor.start()
        try:
            webview.start()
        finally:
            if window_closed is not None:
                window_closed.set()
            if monitor_stop is not None:
                monitor_stop.set()
            if monitor is not None:
                try:
                    monitor.join(timeout=10)
                except Exception:
                    pass
        if failures:
            raise failures[0]
        failure = _native_child_failure([sync_child])
        if failure is not None:
            raise failure
    finally:
        if server is not None:
            server.should_exit = True
        if api_thread is not None:
            try:
                api_thread.join(timeout=10)
            except Exception:
                pass
        if listener is not None:
            listener.close()
        if sync_child is not None:
            _cleanup_children([sync_child])
        if previous_cert_dir is None:
            os.environ.pop("EXPENSE_TRACKER_CERT_DIR", None)
        else:
            os.environ["EXPENSE_TRACKER_CERT_DIR"] = previous_cert_dir
        if guard_acquired:
            _remove_stale_metadata()
            _release_instance_guard()


def _ocr_smoke_check() -> None:
    import onnxruntime  # noqa: F401
    from ingestion.receipt.rapidocr_engine import _get_rapid_engine
    if _get_rapid_engine() is None: raise RuntimeError("RapidOCR engine failed to initialize")


def _database_smoke_check(state: str) -> None:
    import importlib
    previous = {name: os.environ.get(name) for name in ("EXPENSE_TRACKER_DATA_DIR", "DB_PATH", "DATABASE_URL")}
    try:
        os.environ["EXPENSE_TRACKER_DATA_DIR"] = state
        target = os.path.join(state, "expense_tracker.db")
        os.environ["DB_PATH"] = target
        os.environ.pop("DATABASE_URL", None)
        db = importlib.import_module("db")
        if getattr(db, "DB_PATH", None) != target:
            db = importlib.reload(db)
        db.init_db()
        with db.get_engine().connect() as connection:
            connection.exec_driver_sql("SELECT 1").scalar_one()
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _run_database_smoke(state: str, children: list) -> None:
    """Run DB initialization in a fresh interpreter to avoid parent imports."""
    smoke_env = dict(os.environ, EXPENSE_TRACKER_DATA_DIR=state)
    for name in ("DATABASE_URL", "DB_PATH", "BACKUP_DIR"):
        smoke_env.pop(name, None)
    process = subprocess.Popen(_mode_command("--db-smoke", state), cwd=_project_dir(),
                               env=smoke_env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while process.poll() is None:
            _assert_children_alive(children, "database smoke check")
            time.sleep(0.1)
        if process.returncode:
            raise RuntimeError(f"Database smoke check failed with exit code {process.returncode}")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


def _assert_children_alive(children: list, phase: str) -> None:
    exited = [child for child in children if child.poll() is not None]
    if exited:
        raise RuntimeError(f"A service exited during {phase}")


def _smoke_check() -> None:
    import streamlit  # noqa: F401
    from notifications import _build_email_message
    _build_email_message("smoke@example.com", "smoke@example.com", "Smoke", "<p>OK</p>")
    project = _project_dir()
    if not os.path.isfile(os.path.join(project, "app.py")): raise RuntimeError("Packaged app.py is missing")
    ports = {"streamlit": _free_local_port()}
    if os.path.isfile(os.path.join(project, "api.py")):
        ports["api"] = _free_local_port()
        while ports["api"] == ports["streamlit"]: ports["api"] = _free_local_port()
    children = []
    with tempfile.TemporaryDirectory(prefix="expense-tracker-smoke-") as state:
        try:
            children = _start_services(project, state, ports=ports, isolated=True)
            _wait_for_health(_server_healthy, ports["streamlit"], children=children)
            if len(children) > 1: _wait_for_health(_api_healthy, ports["api"], children=children)
            _assert_children_alive(children, "service health checks")
            _run_database_smoke(state, children)
            _assert_children_alive(children, "database smoke check")
            _ocr_smoke_check()
            _assert_children_alive(children, "OCR smoke check")
        finally:
            _cleanup_children(children)


def _free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0)); return sock.getsockname()[1]


def _server_healthy(port: int) -> bool:
    try:
        url = (f"https://127.0.0.1:{port}/_stcore/health" if _tls_enabled()
               else f"http://127.0.0.1:{port}/_stcore/health")
        kwargs = {"timeout": 2}
        if url.startswith("https:"):
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            kwargs["context"] = context
        with urllib.request.urlopen(url, **kwargs) as response: return response.status == 200
    except Exception: return False


def _api_healthy(port: int) -> bool:
    try:
        url = (f"https://127.0.0.1:{port}/health" if _sync_tls_enabled()
               else f"http://127.0.0.1:{port}/health")
        kwargs = {"timeout": 2}
        if url.startswith("https:"):
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            kwargs["context"] = context
        with urllib.request.urlopen(url, **kwargs) as response:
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
    if len(sys.argv) == 3 and sys.argv[1] == "--db-smoke": _database_smoke_check(sys.argv[2]); return
    if len(sys.argv) == 2 and sys.argv[1] == "--ocr-smoke": _ocr_smoke_check(); return
    # The desktop app is the default. --desktop still works, for old shortcuts.
    if sys.argv[1:] != ["--browser"]:
        try: _run_desktop()
        except Exception as exc: _fail(str(exc))
        return
    try:
        configured = _configured_ports()
    except Exception as exc:
        _fail(str(exc)); return
    project = _project_dir()
    if not os.path.isfile(os.path.join(project, "app.py")):
        chosen = _ask_for_project()
        if chosen and os.path.isfile(os.path.join(chosen, "app.py")): project = chosen; _save_project(chosen)
        else: _fail("Could not find app.py.\n\nSelect the Expense Tracker project folder (the one containing app.py) in the dialog.")
    children = []
    guard_acquired = False
    try:
        ports = {"streamlit": configured["streamlit"]}
        if os.path.isfile(os.path.join(project, "api.py")): ports["api"] = configured["api"]
        guard_acquired = _acquire_instance_guard(ports)
        if not guard_acquired: return
        children = _start_services(project, _prepare_state(project), ports=ports)
        _wait_for_health(_server_healthy, ports["streamlit"], children=children)
        if len(children) > 1: _wait_for_health(_api_healthy, ports["api"], children=children)
        webbrowser.open(_local_url(ports["streamlit"])); _supervise_children(children, wait=supervise)
    except Exception as exc: _fail(str(exc))
    finally:
        _cleanup_children(children)
        if guard_acquired: _remove_stale_metadata()
        _release_instance_guard()


if __name__ == "__main__": main()
