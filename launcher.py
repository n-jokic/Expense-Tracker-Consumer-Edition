"""
ExpenseTracker.exe — desktop launcher for the Expense Tracker app.

Starts the Streamlit server (and the phone-sync API) from the project folder
this executable lives in, then opens your browser at http://localhost:8501.
If the server is already running it just opens the browser.
"""

import os
import filecmp
import json
import shlex
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

APP_PORT = int(os.environ.get("STREAMLIT_SERVER_PORT", 8501))
APP_URL = f"http://localhost:{APP_PORT}"
API_PORT = 8502
LAUNCHER_VERSION = "1.2.1"
INSTANCE_MUTEX_NAME = "Local\\ExpenseTrackerLauncher"
INSTANCE_METADATA = "launcher-instance.json"
HEALTH_TIMEOUT = 90

_mutex_handle = None


def _instance_metadata_path() -> str:
    return os.path.join(_state_dir(), INSTANCE_METADATA)


def _read_instance_metadata() -> dict | None:
    try:
        with open(_instance_metadata_path(), encoding="utf-8") as f:
            value = json.load(f)
        if (set(value) == {"pid", "version", "ports"} and
                isinstance(value["pid"], int) and isinstance(value["version"], str) and
                isinstance(value["ports"], dict)):
            return value
    except (OSError, ValueError, TypeError):
        pass
    return None


def _write_instance_metadata(ports: dict, version: str = LAUNCHER_VERSION) -> None:
    os.makedirs(_state_dir(), exist_ok=True)
    with open(_instance_metadata_path(), "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "version": version, "ports": ports}, f)


def _process_image(pid: int) -> str | None:
    if os.name != "nt":
        return None
    import ctypes
    process = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    try:
        size = ctypes.c_uint32(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                process, 0, buffer, ctypes.byref(size)):
            return buffer.value
    finally:
        ctypes.windll.kernel32.CloseHandle(process)
    return None


def _process_command_line(pid: int) -> str | None:
    if os.name != "nt":
        return None
    try:
        query = ("Get-CimInstance Win32_Process -Filter 'ProcessId = %d' "
                 "| Select-Object -ExpandProperty CommandLine") % pid
        return subprocess.check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
            text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _owned_launcher(pid: int) -> bool:
    image = _process_image(pid)
    if image is None:
        return False
    expected_image = os.path.realpath(
        sys.executable if getattr(sys, "frozen", False) else sys.executable)
    if os.path.normcase(os.path.realpath(image)) != os.path.normcase(expected_image):
        return False
    if getattr(sys, "frozen", False):
        return True
    if os.path.basename(image).lower() not in {"python.exe", "pythonw.exe"}:
        return False
    command = _process_command_line(pid)
    if not command:
        return False
    expected_script = os.path.normcase(os.path.realpath(__file__))
    try:
        parts = shlex.split(command, posix=False)
    except ValueError:
        return False
    return any(os.path.normcase(os.path.realpath(part.strip('"'))) == expected_script
               for part in parts[1:])


def _terminate_owned_launcher(pid: int, *, run=None) -> bool:
    if not _owned_launcher(pid):
        return False
    if os.name != "nt":
        return False
    run = run or subprocess.run
    try:
        result = run(["taskkill", "/PID", str(pid), "/T", "/F"],
                     check=False, capture_output=True, text=True,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0
    except OSError:
        return False


def _create_mutex(name: str):
    if os.name != "nt":
        return object(), False
    import ctypes
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, name)
    if not handle:
        raise OSError("Could not create launcher mutex")
    already_exists = ctypes.windll.kernel32.GetLastError() == 183
    return handle, already_exists


def _release_mutex(handle) -> None:
    if handle and os.name == "nt":
        import ctypes
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except (TypeError, ctypes.ArgumentError):
            pass


def _version_key(version: str) -> tuple:
    try:
        return tuple(int(part) for part in version.split("."))
    except (AttributeError, ValueError):
        return ()


def _acquire_instance_guard(ports: dict, *, version: str = LAUNCHER_VERSION,
                            create_mutex=None, owned_launcher=None,
                            terminate_launcher=None) -> bool:
    """Acquire the guard; return False when an owned same-version app is ready."""
    global _mutex_handle
    create_mutex = create_mutex or _create_mutex
    owned_launcher = owned_launcher or _owned_launcher
    terminate_launcher = terminate_launcher or _terminate_owned_launcher
    handle, already_exists = create_mutex(INSTANCE_MUTEX_NAME)
    if not already_exists:
        record = _read_instance_metadata()
        occupied = (_server_healthy(ports.get("streamlit", APP_PORT)) or
                    _api_healthy(ports.get("api", API_PORT)))
        if occupied and (not record or not owned_launcher(record["pid"])):
            _release_mutex(handle)
            raise RuntimeError("Cannot safely reuse an unowned Expense Tracker server")
        _mutex_handle = handle
        _write_instance_metadata(ports, version)
        return True
    _release_mutex(handle)
    record = _read_instance_metadata()
    if record and record["version"] == version and owned_launcher(record["pid"]):
        if _server_healthy(record["ports"].get("streamlit", APP_PORT)):
            webbrowser.open(f"http://localhost:{record['ports'].get('streamlit', APP_PORT)}")
            return False
    if record and _version_key(record["version"]) < _version_key(version):
        if not owned_launcher(record["pid"]):
            raise RuntimeError("Cannot safely upgrade: existing launcher ownership could not be verified")
        if not terminate_launcher(record["pid"]):
            raise RuntimeError("Cannot safely upgrade: existing launcher could not be closed")
        for _ in range(20):
            time.sleep(0.05)
            handle, exists = create_mutex(INSTANCE_MUTEX_NAME)
            if not exists:
                _mutex_handle = handle
                _write_instance_metadata(ports, version)
                return True
            _release_mutex(handle)
    raise RuntimeError("Another Expense Tracker launcher is active or ownership is unknown")


def _release_instance_guard() -> None:
    global _mutex_handle
    _release_mutex(_mutex_handle)
    _mutex_handle = None


def _wait_for_health(check, port: int, timeout: float = HEALTH_TIMEOUT,
                     interval: float = 0.5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check(port):
            return
        time.sleep(interval)
    raise TimeoutError(f"Service on port {port} did not become healthy within {timeout:g} seconds")


def _start_services(project: str, state: str, *, force: bool = False,
                    ports: dict | None = None) -> list:
    ports = ports or {"streamlit": APP_PORT, "api": API_PORT}
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    child_env = dict(os.environ, EXPENSE_TRACKER_DATA_DIR=state,
                     EXPENSE_TRACKER_STREAMLIT_PORT=str(ports["streamlit"]),
                     EXPENSE_TRACKER_API_PORT=str(ports["api"]))
    children = []
    try:
        if force or not _server_healthy(ports["streamlit"]):
            children.append(subprocess.Popen(_mode_command("--streamlit"), cwd=project,
                                             env=child_env, creationflags=creationflags))
        if os.path.isfile(os.path.join(project, "api.py")) and (force or not _api_healthy(ports["api"])):
            children.append(subprocess.Popen(_mode_command("--api"), cwd=project,
                                             env=child_env, creationflags=creationflags))
    except Exception:
        _cleanup_children(children)
        raise
    return children


def _supervise_children(children: list, *, wait: bool = True) -> None:
    if not wait:
        return
    while any(child.poll() is None for child in children):
        time.sleep(1)


def _free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _cleanup_children(children: list) -> None:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            if child.poll() is None:
                child.kill()


def _saved_project() -> str | None:
    ini = _ini_path()
    try:
        with open(ini, "r", encoding="utf-8", errors="replace") as f:
            path = f.read().strip()
        if path and os.path.isfile(os.path.join(path, "app.py")):
            return path
    except Exception:
        # Corrupt INI / unreadable file must never crash the no-console exe.
        pass
    return None


def _save_project(path: str) -> None:
    ini = _ini_path()
    try:
        os.makedirs(os.path.dirname(ini), exist_ok=True)
        with open(ini, "w", encoding="utf-8") as f:
            f.write(path)
    except OSError:
        pass


def _project_dir() -> str:
    """The project folder: remembered location, then wherever app.py sits
    next to (or above) this exe/script, then the current directory."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    saved = _saved_project()
    if saved:
        return saved
    candidates = [getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)),
                  os.path.dirname(sys.executable)]
    if getattr(sys, "frozen", False):
        candidates.append(os.getcwd())
    # Also probe the script's own directory (covers `python launcher.py`,
    # where sys.executable is the interpreter, not the script folder).
    candidates.append(os.path.dirname(os.path.abspath(__file__)))
    for d in candidates:
        if os.path.isfile(os.path.join(d, "app.py")):
            return d
    for d in candidates:
        parent = os.path.dirname(d)
        if os.path.isfile(os.path.join(parent, "app.py")):
            return parent
    return candidates[0]


def _ini_path() -> str:
    """The launcher's settings file: next to the exe when writable, else in
    the user's roaming profile (e.g. the exe lives in Program Files)."""
    side_by_side = os.path.join(os.path.dirname(sys.executable), "ExpenseTracker.ini")
    if os.path.isdir(os.path.dirname(side_by_side)):
        try:
            probe = os.path.join(os.path.dirname(side_by_side), ".dshtest")
            with open(probe, "w") as f:
                f.write("")
            os.remove(probe)
            return side_by_side
        except OSError:
            pass
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "ExpenseTracker", "ExpenseTracker.ini")


def _ask_for_project() -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askdirectory(
            title="Select the Expense Tracker project folder (the one containing app.py)")
        root.destroy()
        return path or None
    except Exception:
        return None


def _state_dir() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                        "ExpenseTracker")


def _copy_tree_verified(source: str, destination: str) -> None:
    for root, _, files in os.walk(source):
        relative = os.path.relpath(root, source)
        target = os.path.join(destination, relative)
        os.makedirs(target, exist_ok=True)
        for name in files:
            source_file, target_file = os.path.join(root, name), os.path.join(target, name)
            if not os.path.exists(target_file):
                import shutil
                shutil.copy2(source_file, target_file)
            if not filecmp.cmp(source_file, target_file, shallow=False):
                raise OSError(f"Could not verify migrated file: {name}")


def _prepare_state(project_dir: str) -> str:
    """Migrate a legacy bundled data directory only into an empty user store."""
    state = _state_dir()
    if os.path.isdir(state) and os.listdir(state):
        return state
    os.makedirs(state, exist_ok=True)
    candidates = []
    saved = _saved_project()
    if saved:
        candidates.append(os.path.join(saved, "data"))
    candidates.extend((os.path.join(os.path.dirname(sys.executable), "data"),
                       os.path.join(project_dir, "data")))
    for legacy in candidates:
        if os.path.isdir(legacy):
            _copy_tree_verified(legacy, state)
            break
    return state


def _mode_command(mode: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, mode]
    return [sys.executable, os.path.abspath(__file__), mode]


def _run_streamlit() -> None:
    from streamlit.web.cli import main as streamlit_main
    port = os.environ.get("EXPENSE_TRACKER_STREAMLIT_PORT", str(APP_PORT))
    sys.argv = [sys.argv[0], "run", os.path.join(_project_dir(), "app.py"),
                "--server.address", "0.0.0.0", "--server.port", port,
                "--server.headless", "true", "--global.developmentMode", "false"]
    streamlit_main()


def _windowed_api_log_config() -> dict:
    log_file = os.path.join(_state_dir(), "api.log")
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    handler = {
        "class": "logging.handlers.RotatingFileHandler",
        "formatter": "default",
        "filename": log_file,
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 2,
        "encoding": "utf-8",
    }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"default": {"format": "%(asctime)s %(levelname)s %(message)s"}},
        "handlers": {"file": handler},
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"level": "INFO"},
            "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": False},
        },
    }


def _run_api() -> None:
    import uvicorn
    from api import app
    kwargs = {"host": "0.0.0.0", "port": int(os.environ.get("EXPENSE_TRACKER_API_PORT", API_PORT))}
    if sys.stdout is None or sys.stderr is None:
        kwargs["log_config"] = _windowed_api_log_config()
    if os.environ.get("EXPENSE_TRACKER_TLS") == "1":
        from make_cert import ensure_cert
        cert, key = ensure_cert()
        kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    uvicorn.run(app, **kwargs)


def _smoke_check() -> None:
    """Packaged-build sanity gate (--smoke).

    STRICT: streamlit and sqlcipher3 must import, and app.py must exist in
    the packaged project dir — without these the app cannot run at all.
    TOLERATED: llama_cpp is the OPTIONAL local-AI runtime
    (requirements-ai.txt); build_exe.bat never installs it, the app shows an
    actionable "runtime missing" notice without it, and demanding it here
    made every standard build fail its own smoke test (PKG-01 fix).
    """
    import streamlit  # noqa: F401
    import sqlcipher3  # noqa: F401
    from notifications import _build_email_message
    _build_email_message("smoke@example.com", "smoke@example.com", "Smoke", "<p>OK</p>")
    if not os.path.isfile(os.path.join(_project_dir(), "app.py")):
        raise RuntimeError("Packaged app.py is missing")
    project = _project_dir()
    state = _prepare_state(project)
    ports = {"streamlit": _free_local_port(), "api": _free_local_port()}
    children = []
    try:
        children = _start_services(project, state, force=True, ports=ports)
        _wait_for_health(_server_healthy, ports["streamlit"])
        if os.path.isfile(os.path.join(project, "api.py")):
            _wait_for_health(_api_healthy, ports["api"])
        import llama_cpp  # noqa: F401
    except ImportError:
        pass  # optional runtime; the UI degrades gracefully without it
    finally:
        _cleanup_children(children)
    import sqlcipher3  # noqa: F401 - import is the SQLCipher smoke check
    _ocr_smoke_check()


def _ocr_smoke_check() -> None:
    """Strictly validate the bundled RapidOCR + ONNX Runtime path."""
    import onnxruntime  # noqa: F401
    from ingestion.receipt.rapidocr_engine import _get_rapid_engine

    if _get_rapid_engine() is None:
        raise RuntimeError("RapidOCR engine failed to initialize")


def _fail(message: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "Expense Tracker", 0x10)
    except Exception:
        print(message)
    sys.exit(1)


def _server_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health",
                                    timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _api_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health",
                                    timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def main(*, supervise: bool = True) -> None:
    if len(sys.argv) == 2 and sys.argv[1] == "--streamlit":
        _run_streamlit()
        return
    if len(sys.argv) == 2 and sys.argv[1] == "--api":
        _run_api()
        return
    if len(sys.argv) == 2 and sys.argv[1] == "--smoke":
        _smoke_check()
        return
    if len(sys.argv) == 2 and sys.argv[1] == "--ocr-smoke":
        _ocr_smoke_check()
        return
    project = _project_dir()
    if not os.path.isfile(os.path.join(project, "app.py")):
        chosen = _ask_for_project()
        if chosen and os.path.isfile(os.path.join(chosen, "app.py")):
            project = chosen
            _save_project(chosen)
        else:
            _fail("Could not find app.py.\n\nSelect the Expense Tracker "
                  "project folder (the one containing app.py) in the dialog.")

    children = []
    try:
        if not _acquire_instance_guard({"streamlit": APP_PORT, "api": API_PORT}):
            return
        state = _prepare_state(project)
        children = _start_services(project, state)
        _wait_for_health(_server_healthy, APP_PORT)
        if os.path.isfile(os.path.join(project, "api.py")):
            _wait_for_health(_api_healthy, API_PORT)
        webbrowser.open(APP_URL)
        _supervise_children(children, wait=supervise)
    except (RuntimeError, TimeoutError) as exc:
        _fail(str(exc))
    finally:
        _cleanup_children(children)
        _release_instance_guard()


if __name__ == "__main__":
    main()
