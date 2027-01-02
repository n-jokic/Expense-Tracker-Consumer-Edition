import json
import sys
import socket
import threading
import types

import pytest
# Imported here because it needs the real Thread, which some tests replace.
from fastapi.testclient import TestClient

import launcher


@pytest.fixture(autouse=True)
def daily_jobs_started(monkeypatch):
    """The fake threads below run their target at once, and this loop has no end."""
    from services import daily_jobs
    started = []
    monkeypatch.setattr(daily_jobs, "start", started.append)
    return started


def test_desktop_mode_requires_pywebview(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(RuntimeError, match="requires pywebview"):
        launcher._run_desktop()


def test_second_native_instance_foregrounds_same_version_without_starting_children(monkeypatch):
    record = {
        "pid": 1234,
        "version": launcher.LAUNCHER_VERSION,
        "ports": {"desktop": 41234, "api": 9902},
    }
    calls = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902, raising=False)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_read_instance_metadata", lambda: record)
    monkeypatch.setattr(launcher, "_desktop_healthy", lambda port: True, raising=False)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: True)
    monkeypatch.setattr(launcher, "_foreground_existing_window",
                        lambda value: calls.append(value), raising=False)
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda *args, **kwargs: pytest.fail("second instance started a child"))

    launcher._run_desktop()

    assert calls == [record]


def test_native_second_start_does_not_prepare_state_before_guard(monkeypatch, tmp_path):
    events = []

    class Listener:
        def getsockname(self):
            return ("127.0.0.1", 41234)

        def close(self):
            events.append("close")

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_bind_native_listener",
                        lambda excluded: events.append("listener") or Listener())
    monkeypatch.setattr(launcher, "_prepare_state",
                        lambda: events.append("state") or str(tmp_path))
    monkeypatch.setattr(launcher, "_acquire_instance_guard",
                        lambda *args, **kwargs: events.append("guard") or False)

    launcher._run_desktop()

    assert events == ["listener", "guard", "close"]


def test_incompatible_native_instance_is_rejected_without_terminating_it(monkeypatch, tmp_path):
    record = {
        "pid": 4321,
        "version": "1.2.0",
        "ports": {"desktop": 41234, "api": 9902},
    }
    probe = object()
    released = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902, raising=False)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (probe, True))
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_read_instance_metadata", lambda: record)
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda *args, **kwargs: pytest.fail("incompatible process was replaced"))

    with pytest.raises(RuntimeError, match="already active"):
        launcher._run_desktop()

    assert released == [(probe, False)]


def test_desktop_mode_starts_secret_url_and_stops_servers(monkeypatch, tmp_path):
    calls = {}
    socket_options = []
    real_socket = launcher.socket.socket

    class RecordingSocket:
        def __init__(self, *args, **kwargs):
            self._socket = real_socket(*args, **kwargs)

        def setsockopt(self, *args):
            socket_options.append(args)
            self._socket.setsockopt(*args)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def __getattr__(self, name):
            return getattr(self._socket, name)

    monkeypatch.setattr(launcher.socket, "socket", RecordingSocket)

    class Server:
        should_exit = False

        def __init__(self, config):
            calls["config"] = config

        def run(self, sockets=None):
            calls["ran"] = True
            calls["sockets"] = sockets
            calls["port"] = sockets[0].getsockname()[1]

    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target
            self.alive = True

        def start(self):
            calls["thread_started"] = True
            self.target()

        def is_alive(self):
            return self.alive

        def join(self, timeout):
            calls["join_timeout"] = timeout

    class Webview:
        settings = {"ALLOW_DOWNLOADS": False}

        def create_window(self, title, url, **kwargs):
            calls["window"] = (title, url, kwargs)

        def start(self):
            calls["webview_started"] = True

    class Child:
        returncode = None
        terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            self.returncode = 0

    fake_uvicorn = types.SimpleNamespace(
        Config=lambda app, **kwargs: (app, kwargs), Server=Server)
    monkeypatch.setitem(sys.modules, "webview", Webview())
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setattr(launcher.threading, "Thread", Thread)
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.delenv("EXPENSE_TRACKER_API_PORT", raising=False)
    monkeypatch.delenv("EXPENSE_TRACKER_SYNC_PORT", raising=False)
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    monkeypatch.setattr(launcher, "_desktop_healthy", lambda port: False)
    api_health = iter((False, True))
    monkeypatch.setattr(launcher, "_api_healthy",
                        lambda port: next(api_health, True))
    def fake_popen(command, **kwargs):
        calls["sync_command"] = command
        calls["sync_env"] = kwargs["env"]
        return calls.setdefault("sync_child", Child())
    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(launcher, "_desktop_application", lambda secret: (
        calls.setdefault("cert_dir", launcher.os.environ.get("EXPENSE_TRACKER_CERT_DIR")),
        calls.setdefault("secret", secret), calls.setdefault("env_secret", launcher.os.environ.get("EXPENSE_TRACKER_DESKTOP_SECRET")), object()
    )[3])
    monkeypatch.setattr(launcher, "_desktop_ready", lambda port: True)
    monkeypatch.setenv("EXPENSE_TRACKER_DESKTOP_SECRET", "previous")
    monkeypatch.delenv("EXPENSE_TRACKER_CERT_DIR", raising=False)

    launcher._run_desktop(supervise=False)

    title, url, options = calls["window"]
    assert title == "Expense Tracker"
    assert url.startswith(f"http://127.0.0.1:{calls['port']}/#startup_secret=")
    assert calls["secret"] in url
    # The QR code (this process) and the sync API (child) share one certificate.
    assert calls["cert_dir"] == calls["sync_env"]["EXPENSE_TRACKER_CERT_DIR"] == str(tmp_path / "certs")
    assert "EXPENSE_TRACKER_CERT_DIR" not in launcher.os.environ
    assert options == {"width": 960, "height": 640, "min_size": (960, 640)}
    assert calls["thread_started"] and calls["webview_started"]
    assert Webview.settings["ALLOW_DOWNLOADS"] is True
    assert calls["config"][1]["host"] == "127.0.0.1"
    assert calls["config"][1]["port"] == calls["port"]
    assert len(calls["sockets"]) == 1
    assert calls["config"][1]["log_level"] == "error"
    assert calls["config"][0] is not None
    assert calls["join_timeout"] == 10
    expected_option = (getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR)
                       if launcher.os.name == "nt" else socket.SO_REUSEADDR)
    assert socket_options == [(socket.SOL_SOCKET, expected_option, 1)]
    assert launcher.os.environ["EXPENSE_TRACKER_DESKTOP_SECRET"] == "previous"
    assert calls["env_secret"] == "previous"
    assert calls["sync_command"][-1] == "--api"
    assert calls["sync_env"]["EXPENSE_TRACKER_API_PORT"] == "8502"
    assert calls["sync_env"]["EXPENSE_TRACKER_SYNC_PORT"] == "8502"
    assert "EXPENSE_TRACKER_DESKTOP_SECRET" not in calls["sync_env"]
    assert calls["sync_child"].terminated
    assert calls["config"][1]["host"] == "127.0.0.1"
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()
    assert calls["config"]


def test_native_sync_port_honors_legacy_sync_setting(monkeypatch):
    monkeypatch.delenv("EXPENSE_TRACKER_API_PORT", raising=False)
    monkeypatch.setenv("EXPENSE_TRACKER_SYNC_PORT", "9903")
    assert launcher._configured_sync_port() == 9903


@pytest.mark.parametrize("broken", ["application", "database"])
def test_native_startup_failure_cleans_sync_child_and_releases_mutex(broken, monkeypatch, tmp_path):
    class Child:
        returncode = None
        terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            self.returncode = 0

    child = Child()
    handle = object()
    released = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (handle, False))
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    monkeypatch.setattr(launcher, "_desktop_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_start_sync_api", lambda project, state, port: child)

    def fail(*_args):
        raise RuntimeError("desktop startup failed")

    monkeypatch.setattr(launcher, "_desktop_application",
                        fail if broken == "application" else lambda secret: object())
    if broken == "database":  # for example a file of a newer version (NJO-195)
        import db
        monkeypatch.setattr(db, "get_engine", fail)

    with pytest.raises(RuntimeError, match="desktop startup failed"):
        launcher._run_desktop(supervise=False)

    assert child.terminated
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_native_sync_readiness_failure_cleans_everything(monkeypatch, tmp_path):
    class Child:
        returncode = None
        terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            self.returncode = 0

    class Server:
        should_exit = False

        def __init__(self, config):
            pass

    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target

        def start(self):
            pass

        def is_alive(self):
            return True

        def join(self, timeout):
            pass

    child = Child()
    handle = object()
    released = []
    waits = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(
        Config=lambda app, **kwargs: (app, kwargs), Server=Server))
    monkeypatch.setattr(launcher.threading, "Thread", Thread)
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (handle, False))
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    monkeypatch.setattr(launcher, "_desktop_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_start_sync_api", lambda project, state, port: child)

    def fail_wait(check, port, **kwargs):
        waits.append((check, port, kwargs["children"]))
        raise RuntimeError("paired Sync API readiness failed")

    monkeypatch.setattr(launcher, "_wait_for_health", fail_wait)
    monkeypatch.setattr(launcher, "_desktop_application", lambda secret: object())

    with pytest.raises(RuntimeError, match="readiness failed"):
        launcher._run_desktop(supervise=False)

    assert waits and waits[0][1] == 9902 and waits[0][2] == [child]
    assert child.terminated
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_native_sync_child_death_during_desktop_readiness_cleans_everything(monkeypatch, tmp_path):
    class Listener:
        def __init__(self):
            self.closed = False

        def getsockname(self):
            return ("127.0.0.1", 41234)

        def close(self):
            self.closed = True

    class Child:
        returncode = None
        terminated = False
        waited = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = 0

        def wait(self, timeout):
            self.waited = True
            self.returncode = 0

    class Server:
        should_exit = False

        def __init__(self, config):
            pass

        def run(self, sockets=None):
            pass

    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

        def is_alive(self):
            return True

        def join(self, timeout):
            pass

    child = Child()
    listener = Listener()
    handle = object()
    released = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(
        Config=lambda app, **kwargs: (app, kwargs), Server=Server))
    monkeypatch.setattr(launcher.threading, "Thread", Thread)
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_bind_native_listener", lambda excluded: listener)

    def acquire(*args, **kwargs):
        launcher._mutex_handle = handle
        (tmp_path / launcher.INSTANCE_METADATA).write_text("metadata", encoding="utf-8")
        return True

    monkeypatch.setattr(launcher, "_acquire_instance_guard", acquire)
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_start_sync_api", lambda project, state, port: child)
    monkeypatch.setattr(launcher, "_desktop_application", lambda secret: object())
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_desktop_ready",
                        lambda port: setattr(child, "returncode", 17) or False)
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)

    with pytest.raises(RuntimeError, match="17"):
        launcher._run_desktop(supervise=False)

    assert child.waited
    assert listener.closed
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_native_supervisor_destroys_window_after_child_exit():
    class Stop:
        def wait(self, interval):
            return False

    class Closed:
        def is_set(self):
            return False

    class Child:
        returncode = 23

        def poll(self):
            return self.returncode

    webview = types.SimpleNamespace()
    webview.destroyed = False
    webview.destroy = lambda: setattr(webview, "destroyed", True)
    failures = []

    launcher._supervise_native_children(
        [Child()], Stop(), Closed(), webview, failures)

    assert webview.destroyed
    assert len(failures) == 1
    assert "23" in str(failures[0])


def test_desktop_ready_uses_nonsecret_health_endpoint(monkeypatch):
    seen = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return b'{"status": "ok"}'

    def urlopen(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return Response()

    monkeypatch.setattr(launcher.urllib.request, "urlopen", urlopen)

    assert launcher._desktop_ready(4567)
    assert seen["url"] == "http://127.0.0.1:4567/health"
    assert "data" not in seen["kwargs"]
    assert "/api/web/v1/session/exchange" not in seen["url"]


def test_readiness_polling_never_transmits_or_consumes_the_startup_secret(monkeypatch, tmp_path):
    """N2 adversarial: the launcher readiness loop polls the nonsecret /health
    endpoint repeatedly (including not-ready responses) without ever putting the
    startup secret on the wire, and the secret it hands to the WebView URL still
    exchanges successfully afterwards -- the UI is the sole startup-secret
    exchange path and readiness never burns the secret."""
    requests_made = []

    class Response:
        def __init__(self, payload):
            self.status = 200
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return self._payload

    polls = iter((b'{"status": "starting"}', b'{"status": "starting"}', b'{"status": "ok"}'))

    def urlopen(url, **kwargs):
        requests_made.append((url, kwargs))
        return Response(next(polls, b'{"status": "ok"}'))

    monkeypatch.setattr(launcher.urllib.request, "urlopen", urlopen)

    class Listener:
        def getsockname(self):
            return ("127.0.0.1", 41234)

        def close(self):
            pass

    class Child:
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout):
            self.returncode = 0

    class Server:
        should_exit = False

        def __init__(self, config):
            pass

        def run(self, sockets=None):
            pass

    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

        def is_alive(self):
            return True

        def join(self, timeout):
            pass

    windows = []
    captured = {}

    def desktop_application(secret):
        from server.desktop.sessions import DesktopSessionStore
        captured["secret"] = secret
        captured["store"] = DesktopSessionStore(startup_secret=secret)
        return object()

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(
        settings={}, create_window=lambda *args, **kwargs: windows.append((args, kwargs)),
        start=lambda: None))
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(
        Config=lambda app, **kwargs: (app, kwargs), Server=Server))
    monkeypatch.setattr(launcher.threading, "Thread", Thread)
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_bind_native_listener", lambda excluded: Listener())
    monkeypatch.setattr(launcher, "_acquire_instance_guard", lambda *args, **kwargs: True)
    monkeypatch.setattr(launcher, "_remove_stale_metadata", lambda: None, raising=False)
    monkeypatch.setattr(launcher, "_release_instance_guard", lambda: None, raising=False)
    monkeypatch.setattr(launcher, "_start_sync_api", lambda project, state, port: Child())
    monkeypatch.setattr(launcher, "_desktop_application", desktop_application)
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)

    launcher._run_desktop(supervise=False)

    secret = captured["secret"]
    assert secret, "launcher generated a startup secret"

    # Two not-ready polls plus the ready poll, all against the nonsecret endpoint.
    assert len(requests_made) == 3
    assert all(url == "http://127.0.0.1:41234/health" for url, _kwargs in requests_made)
    for url, kwargs in requests_made:
        assert secret not in url
        assert secret not in repr(kwargs)
        assert "data" not in kwargs

    # The secret reaches exactly one destination: the WebView URL fragment.
    assert len(windows) == 1
    window_args = windows[0][0]
    url = window_args[1]
    assert url == f"http://127.0.0.1:41234/#startup_secret={secret}"

    # Poll-then-exchange: the readiness loop never invalidated the secret, so the
    # legitimate UI exchange path still succeeds afterwards.
    from server.desktop.app import create_app

    with TestClient(create_app(session_store=captured["store"])) as client:
        response = client.post("/api/web/v1/session/exchange", json={"secret": secret})
    assert response.status_code == 200
    assert response.json() == {"ready": True}


def test_closing_the_window_leaves_a_complete_database_file(monkeypatch, tmp_path):
    """The newest entries must not stay in the -wal file (NJO-79)."""
    import db

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_ENCRYPTION_DONE", False)
    wal = tmp_path / "ledger.db-wal"
    seen = []

    def use_the_app():
        with db.get_engine().begin() as connection:
            connection.exec_driver_sql("CREATE TABLE entry (id INTEGER)")
        seen.append(wal.stat().st_size > 0)

    child = types.SimpleNamespace(poll=lambda: None, terminate=lambda: None,
                                  wait=lambda timeout: None)
    listener = types.SimpleNamespace(getsockname=lambda: ("127.0.0.1", 41234),
                                     close=lambda: None)
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(
        settings={}, create_window=lambda *args, **kwargs: None, start=use_the_app))
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(
        Config=lambda app, **kwargs: None,
        Server=lambda config: types.SimpleNamespace(run=lambda sockets: None)))
    monkeypatch.setattr(launcher.threading, "Thread", lambda **kwargs: types.SimpleNamespace(
        start=lambda: None, is_alive=lambda: True, join=lambda timeout: None))
    for name, value in {
            "_project_dir": str(tmp_path), "_state_dir": str(tmp_path),
            "_prepare_state": str(tmp_path), "_configured_sync_port": 9902,
            "_bind_native_listener": listener, "_acquire_instance_guard": True,
            "_release_instance_guard": None, "_start_sync_api": child,
            "_desktop_application": object(), "_wait_for_health": None,
            "_desktop_ready": True}.items():
        monkeypatch.setattr(launcher, name, lambda *args, _value=value, **kwargs: _value)

    launcher._run_desktop(supervise=False)

    assert seen == [True]
    assert not wal.exists()


def test_concurrent_native_startup_waits_for_owner_metadata_then_foregrounds(monkeypatch):
    """Startup race: a second native launch taken while the first owner is still
    mid-startup must WAIT for complete, healthy metadata (missing -> wait,
    unhealthy -> wait, healthy -> foreground) instead of erroring on the
    incomplete state, and must never start children of its own."""
    record = {
        "pid": 1234,
        "version": launcher.LAUNCHER_VERSION,
        "ports": {"desktop": 41234, "api": 9902},
    }
    ticks = []
    metadata_written = threading.Event()
    services_ready = threading.Event()
    foregrounded = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902, raising=False)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda *args, **kwargs: None)

    def read_metadata():
        return record if metadata_written.is_set() else None

    monkeypatch.setattr(launcher, "_read_instance_metadata", read_metadata)

    def fake_sleep(interval):
        ticks.append(interval)
        if len(ticks) == 1:
            metadata_written.set()
        elif len(ticks) == 2:
            services_ready.set()

    monkeypatch.setattr(launcher.time, "sleep", fake_sleep)
    monkeypatch.setattr(launcher, "_desktop_healthy",
                        lambda port: services_ready.is_set(), raising=False)
    monkeypatch.setattr(launcher, "_api_healthy",
                        lambda port: services_ready.is_set())
    monkeypatch.setattr(launcher, "_foreground_existing_window",
                        foregrounded.append, raising=False)
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda *args, **kwargs: pytest.fail(
                            "second instance started a child while waiting"))

    launcher._run_desktop()

    assert ticks == [0.1, 0.1]
    assert foregrounded == [record]


def test_native_prepare_state_runs_only_after_guard_holds_mutex(monkeypatch, tmp_path):
    events = []
    guard_held = []

    class Listener:
        def getsockname(self):
            return ("127.0.0.1", 41234)

        def close(self):
            events.append("listener-close")

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_bind_native_listener",
                        lambda excluded: events.append("listener") or Listener())

    def acquire(ports, **kwargs):
        events.append("guard")
        guard_held.append(True)
        return True

    monkeypatch.setattr(launcher, "_acquire_instance_guard", acquire)

    def prepare_state():
        assert guard_held, "_prepare_state must run while the instance mutex is held"
        events.append("state")
        raise RuntimeError("stop after serialized state preparation")

    monkeypatch.setattr(launcher, "_prepare_state", prepare_state)
    monkeypatch.setattr(launcher, "_remove_stale_metadata",
                        lambda: events.append("cleanup"), raising=False)
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda *args, **kwargs: events.append("release"))

    with pytest.raises(RuntimeError, match="stop after serialized state"):
        launcher._run_desktop()

    assert events[:3] == ["listener", "guard", "state"]
    assert events[3:] == ["listener-close", "cleanup", "release"]


def test_native_readiness_polls_sync_child_until_ready_or_death(monkeypatch, tmp_path):
    """Desktop readiness must keep checking the sync child on every iteration
    (not only at spawn time): a child that dies mid-loop while the desktop API
    is not yet ready is detected instead of being waited past."""
    readiness_probes = []
    window_calls = []

    class Listener:
        def __init__(self):
            self.closed = False

        def getsockname(self):
            return ("127.0.0.1", 41234)

        def close(self):
            self.closed = True

    class Child:
        returncode = None
        waited = False

        def poll(self):
            return self.returncode

        def wait(self, timeout):
            self.waited = True
            self.returncode = 0

    class Server:
        should_exit = False

        def __init__(self, config):
            pass

        def run(self, sockets=None):
            pass

    class Thread:
        def __init__(self, target, **kwargs):
            self.target = target

        def start(self):
            pass

        def is_alive(self):
            return True

        def join(self, timeout):
            pass

    child = Child()
    listener = Listener()
    handle = object()
    released = []

    def desktop_ready(port):
        readiness_probes.append(port)
        if len(readiness_probes) == 2:
            child.returncode = 17
        return False

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(
        settings={},
        create_window=lambda *args, **kwargs: window_calls.append((args, kwargs))))
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(
        Config=lambda app, **kwargs: (app, kwargs), Server=Server))
    monkeypatch.setattr(launcher.threading, "Thread", Thread)
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_prepare_state", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_sync_port", lambda: 9902)
    monkeypatch.setattr(launcher, "_bind_native_listener", lambda excluded: listener)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (handle, False))
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    monkeypatch.setattr(launcher, "_desktop_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_start_sync_api", lambda project, state, port: child)
    monkeypatch.setattr(launcher, "_desktop_application", lambda secret: object())
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_desktop_ready", desktop_ready)
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)

    with pytest.raises(RuntimeError, match="17"):
        launcher._run_desktop(supervise=False)

    assert readiness_probes == [41234, 41234]
    assert window_calls == []
    assert child.waited
    assert listener.closed
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_spec_and_requirements_ship_native_shell_assets():
    spec = open("ExpenseTracker.spec", encoding="utf-8").read()
    requirements = open("requirements.txt", encoding="utf-8").read()
    assert '("server", "server")' in spec
    assert '("desktop_ui/dist", "desktop_ui/dist")' in spec
    assert '"webview"' in spec
    assert "pywebview" in requirements


def test_frozen_project_dir_is_the_bundle(monkeypatch, tmp_path):
    bundled = tmp_path / "bundle"
    bundled.mkdir()
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "_MEIPASS", str(bundled), raising=False)
    assert launcher._project_dir() == str(bundled)
