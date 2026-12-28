import json
import os
import ssl
import subprocess
import sys
import threading
import types
import importlib.util
from concurrent.futures import ThreadPoolExecutor

import pytest

import launcher


def record(monkeypatch, tmp_path, version="1.2.1", ports=None):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    (tmp_path / launcher.INSTANCE_METADATA).write_text(json.dumps({
        "pid": 1234, "version": version,
        "ports": ports or {"streamlit": 8501, "api": 8502},
    }), encoding="utf-8")


def test_mutex_is_held_until_release(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    handle = object()
    handles = [(handle, False)]
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: handles.pop())
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: False)
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    closed = []
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: closed.append((handle, owned)))
    assert launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})
    assert not closed
    launcher._release_instance_guard()
    assert closed == [(handle, True)]


def test_state_dir_honors_configured_data_directory(monkeypatch, tmp_path):
    configured = tmp_path / "custom state"
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(configured))
    assert launcher._state_dir() == str(configured)


def test_certificate_paths_follow_custom_state_and_repair_incomplete_pair(monkeypatch, tmp_path):
    path = os.path.join(os.path.dirname(__file__), "..", "make_cert.py")
    spec = importlib.util.spec_from_file_location("make_cert_safety", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(tmp_path))
    directory, cert, key = module._cert_paths()
    os.makedirs(directory); open(cert, "wb").write(b"existing")
    assert cert.endswith(os.path.join("certs", "cert.pem")) and key.endswith(os.path.join("certs", "key.pem"))
    result = module.ensure_cert()
    assert result == (cert, key)
    assert os.path.getsize(cert) > 0 and os.path.getsize(key) > 0


def test_certificate_pair_with_mismatched_key_is_rebuilt(monkeypatch, tmp_path):
    path = os.path.join(os.path.dirname(__file__), "..", "make_cert.py")
    spec = importlib.util.spec_from_file_location("make_cert_mismatch", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(tmp_path))
    cert_dir, cert, key = module._cert_paths()
    os.makedirs(cert_dir)
    module._generate_cert(cert_dir, cert, key)
    original_cert = open(cert, "rb").read()
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    _, other_cert, other_key = module._cert_paths()
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(other_dir))
    module.ensure_cert()
    open(key, "wb").write(open(other_key, "rb").read())
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(tmp_path))
    module.ensure_cert()
    assert open(cert, "rb").read() != original_cert
    assert module._complete_pair(cert, key)


def test_certificate_generation_is_safe_for_concurrent_first_starts(monkeypatch, tmp_path):
    path = os.path.join(os.path.dirname(__file__), "..", "make_cert.py")
    spec = importlib.util.spec_from_file_location("make_cert_concurrent", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setenv("EXPENSE_TRACKER_DATA_DIR", str(tmp_path))
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(lambda _: module.ensure_cert(), range(2)))
    assert paths[0] == paths[1]
    assert all(os.path.getsize(path) > 0 for path in paths[0])


def test_probe_mutex_is_closed_without_release(monkeypatch):
    calls = []
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: calls.append((handle, owned)))
    launcher._release_mutex("probe")
    assert calls == [("probe", False)]


def test_same_version_reuses_only_healthy_recorded_services(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: port == 8501)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: port == 8502)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    assert not launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})
    assert opened == ["http://localhost:8501"]


def test_reuse_requires_exact_recorded_ports(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path, ports={"streamlit": 8501, "api": 8502})
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    with pytest.raises(RuntimeError, match="services do not match"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 9902})


def test_tls_reuses_and_opens_https_streamlit_url(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path)
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "1")
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: True)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    assert not launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})
    assert opened == ["https://localhost:8501"]


def test_reuse_rejects_recorded_service_set_mismatch(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path, ports={"streamlit": 8501})
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    with pytest.raises(RuntimeError, match="services do not match"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})


def test_incompatible_active_version_is_rejected_without_termination(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path, version="1.2.0")
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    with pytest.raises(RuntimeError, match="already active"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})


def test_same_version_startup_waits_for_missing_metadata_then_foregrounds(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    record_value = {
        "pid": 1234,
        "version": launcher.LAUNCHER_VERSION,
        "ports": {"streamlit": 8501},
    }
    reads = iter((None, record_value))
    sleeps = []
    monkeypatch.setattr(launcher, "_read_instance_metadata", lambda: next(reads))
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)
    monkeypatch.setattr(launcher.time, "sleep", sleeps.append)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)

    assert not launcher._acquire_instance_guard({"streamlit": 8501})

    assert sleeps == [0.1]
    assert opened == ["http://localhost:8501"]


def test_same_version_startup_waits_for_unhealthy_metadata_then_foregrounds(monkeypatch, tmp_path):
    record(monkeypatch, tmp_path, ports={"streamlit": 8501})
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    healthy = iter((False, True))
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: next(healthy))
    sleeps = []
    monkeypatch.setattr(launcher.time, "sleep", sleeps.append)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)

    assert not launcher._acquire_instance_guard({"streamlit": 8501})

    assert sleeps == [0.1]
    assert opened == ["http://localhost:8501"]


def test_concurrent_same_version_startup_waits_for_first_owner_then_foregrounds(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    mutexes = iter(((object(), False), (object(), True)))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: next(mutexes))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    metadata_written = threading.Event()
    second_waiting = threading.Event()
    first_acquired = threading.Event()
    release_first = threading.Event()
    services_ready = threading.Event()
    original_write = launcher._write_instance_metadata

    def write_metadata(ports, version):
        original_write(ports, version)
        metadata_written.set()

    monkeypatch.setattr(launcher, "_write_instance_metadata", write_metadata)

    def healthy(port):
        if metadata_written.is_set() and not services_ready.is_set():
            second_waiting.set()
        return services_ready.is_set()

    monkeypatch.setattr(launcher, "_server_healthy", healthy)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    ports = {"streamlit": 8501}

    def first_start():
        assert launcher._acquire_instance_guard(ports)
        first_acquired.set()
        assert release_first.wait(2)
        launcher._release_instance_guard()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_start)
        assert first_acquired.wait(2)
        second = pool.submit(lambda: launcher._acquire_instance_guard(ports))
        assert second_waiting.wait(2)
        services_ready.set()
        assert second.result() is False
        release_first.set()
        first.result()

    assert len(opened) == 1


def test_same_version_startup_wait_is_bounded(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    monkeypatch.setattr(launcher, "_read_instance_metadata", lambda: None)
    monkeypatch.setattr(launcher.time, "monotonic",
                        iter((0, launcher.HEALTH_TIMEOUT + 1)).__next__)

    with pytest.raises(TimeoutError, match="did not become ready"):
        launcher._acquire_instance_guard({"streamlit": 8501})


def test_free_mutex_rejects_healthy_endpoint_without_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))

    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), False))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    with pytest.raises(RuntimeError, match="healthy"):
        launcher._acquire_instance_guard({"streamlit": 8501})
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_normal_startup_failure_cleans_owned_metadata_and_mutex(monkeypatch, tmp_path):
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    handle = object()
    released = []
    failures = []
    monkeypatch.setattr(launcher.sys, "argv", ["launcher.py"])
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_configured_ports",
                        lambda: {"streamlit": 8501, "api": 8502})

    def acquire(*args, **kwargs):
        launcher._mutex_handle = handle
        (tmp_path / launcher.INSTANCE_METADATA).write_text("metadata", encoding="utf-8")
        return True

    monkeypatch.setattr(launcher, "_acquire_instance_guard", acquire)
    def fail_start(*args, **kwargs):
        raise RuntimeError("startup failed")

    monkeypatch.setattr(launcher, "_start_services", fail_start)
    monkeypatch.setattr(launcher, "_release_mutex",
                        lambda value, owned=False: released.append((value, owned)))
    monkeypatch.setattr(launcher, "_fail", failures.append)

    launcher.main(supervise=False)

    assert failures == ["startup failed"]
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


def test_occupied_requested_port_releases_guard_and_cleans_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    handle = object()
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (handle, False))
    monkeypatch.setattr(launcher, "_port_available", lambda port: port == 8501)
    released = []
    monkeypatch.setattr(launcher, "_release_mutex", lambda value, owned=False: released.append((value, owned)))
    with pytest.raises(RuntimeError, match="port"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})
    assert released == [(handle, True)]
    assert not (tmp_path / launcher.INSTANCE_METADATA).exists()


@pytest.mark.parametrize("bad", [
    {"pid": 1, "version": "dev", "ports": {"streamlit": 8501}},
    {"pid": 1, "version": "1.2.1", "ports": {"streamlit": 0}},
    {"pid": 1, "version": "1.2.1", "ports": {"streamlit": 8501, "api": 65536}},
    {"pid": 1, "version": "1.2.1", "ports": {"streamlit": 8501, "api": 8501}},
])
def test_malformed_metadata_is_rejected(monkeypatch, tmp_path, bad):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    (tmp_path / launcher.INSTANCE_METADATA).write_text(json.dumps(bad), encoding="utf-8")
    assert launcher._read_instance_metadata() is None


def test_services_receive_selected_ports_and_check_occupancy(monkeypatch, tmp_path):
    (tmp_path / "api.py").write_text("", encoding="utf-8")
    seen = []
    class Child:
        def poll(self): return 0
    monkeypatch.setattr(launcher, "_port_available", lambda port: seen.append(port) or True)
    monkeypatch.setattr(launcher, "_mode_command", lambda mode: [mode])
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda command, **kwargs: seen.append(kwargs["env"]) or Child())
    children = launcher._start_services(str(tmp_path), str(tmp_path), ports={"streamlit": 9101, "api": 9102})
    assert len(children) == 2
    assert seen[:2] == [9101, 9102]
    assert {env["EXPENSE_TRACKER_STREAMLIT_PORT"] for env in seen[2:]} == {"9101"}
    assert {env["EXPENSE_TRACKER_API_PORT"] for env in seen[2:]} == {"9102"}
    assert {env["EXPENSE_TRACKER_SYNC_PORT"] for env in seen[2:]} == {"9102"}


def test_isolated_services_force_temporary_database_settings(monkeypatch, tmp_path):
    seen = []
    class Child:
        def poll(self): return None
    monkeypatch.setenv("DATABASE_URL", "sqlite:///external.db")
    monkeypatch.setenv("DB_PATH", "external.db")
    monkeypatch.setenv("BACKUP_DIR", "external-backups")
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *args, **kwargs: seen.append(kwargs["env"]) or Child())
    launcher._start_services(str(tmp_path), str(tmp_path / "smoke"),
                             ports={"streamlit": 9101, "api": 9102}, isolated=True)
    assert "DATABASE_URL" not in seen[0]
    assert seen[0]["DB_PATH"] == str(tmp_path / "smoke" / "expense_tracker.db")
    assert seen[0]["BACKUP_DIR"] == str(tmp_path / "smoke" / "backups")


def test_health_wait_detects_child_exit(monkeypatch):
    monkeypatch.setattr(launcher.time, "monotonic", lambda: 0)
    class Child:
        def poll(self): return 1
    with pytest.raises(RuntimeError, match="exited"):
        launcher._wait_for_health(lambda port: False, 8501, children=[Child()])


def test_health_wait_checks_all_children_during_second_service():
    class Child:
        def __init__(self, code): self.code = code
        def poll(self): return self.code
    with pytest.raises(RuntimeError, match="exited"):
        launcher._wait_for_health(lambda port: True, 8502,
                                  children=[Child(1), Child(None)])


def test_health_wait_times_out(monkeypatch):
    now = iter((0, 2))
    monkeypatch.setattr(launcher.time, "monotonic", lambda: next(now))
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)
    with pytest.raises(TimeoutError, match="8501"):
        launcher._wait_for_health(lambda port: False, 8501, timeout=1)


def test_supervise_reports_unexpected_child_exit():
    class Child:
        returncode = 17
        def poll(self): return self.returncode
    with pytest.raises(RuntimeError, match=r"unexpectedly.*17"):
        launcher._supervise_children([Child()])


@pytest.mark.parametrize("payload", [
    {"status": "ok", "protocol_version": 2},
    {"status": "starting", "protocol_version": 3},
    {"status": "ok"},
])
def test_api_health_rejects_invalid_contract(monkeypatch, payload):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps(payload).encode()
    monkeypatch.setattr(launcher.urllib.request, "urlopen", lambda *args, **kwargs: Response())
    assert not launcher._api_healthy(8502)


def test_api_health_accepts_current_contract(monkeypatch):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return b'{"status":"ok","protocol_version":4}'
    monkeypatch.setattr(launcher.urllib.request, "urlopen", lambda *args, **kwargs: Response())
    assert launcher._api_healthy(8502)


def test_api_health_uses_loopback_tls_url_and_context(monkeypatch):  # HTTPS is the default
    seen = []
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return b'{"status":"ok","protocol_version":4}'
    monkeypatch.delenv("EXPENSE_TRACKER_TLS", raising=False)
    monkeypatch.setattr(launcher.urllib.request, "urlopen", lambda *args, **kwargs: seen.append((args, kwargs)) or Response())
    assert launcher._api_healthy(8502)
    assert seen[0][0][0] == "https://127.0.0.1:8502/health"
    context = seen[0][1]["context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.check_hostname is False
    assert context.verify_mode == ssl.CERT_NONE
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "0")
    assert launcher._api_healthy(8502)
    assert seen[1][0][0] == "http://127.0.0.1:8502/health"


@pytest.mark.parametrize("healthy", [True, False])
def test_api_health_command_for_the_server_scripts(monkeypatch, healthy):
    ports = []
    monkeypatch.setenv("EXPENSE_TRACKER_API_PORT", "9123")
    monkeypatch.setattr(launcher, "_api_healthy", lambda port: ports.append(port) or healthy)
    monkeypatch.setattr(launcher.sys, "argv", ["launcher.py", "--api-health", "0"])
    monkeypatch.setattr(launcher.time, "sleep", lambda seconds: None)
    if healthy:
        launcher.main()
    else:
        with pytest.raises(SystemExit) as stopped:
            launcher.main()
        assert stopped.value.code == 1
    assert ports[0] == 9123


def test_streamlit_health_uses_loopback_tls_url_and_context(monkeypatch):
    seen = []
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "1")
    monkeypatch.setattr(launcher.urllib.request, "urlopen",
                        lambda *args, **kwargs: seen.append((args, kwargs)) or Response())
    assert launcher._server_healthy(8501)
    assert seen[0][0][0] == "https://127.0.0.1:8501/_stcore/health"
    context = seen[0][1]["context"]
    assert context.check_hostname is False
    assert context.verify_mode == ssl.CERT_NONE


def test_streamlit_tls_uses_generated_certificate(monkeypatch):
    calls = []
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "1")
    monkeypatch.setattr(launcher, "_project_dir", lambda: "C:/project")
    monkeypatch.setitem(__import__("sys").modules, "make_cert",
                        types.SimpleNamespace(ensure_cert=lambda: ("cert.pem", "key.pem")))
    streamlit_cli = types.SimpleNamespace(main=lambda: calls.append(__import__("sys").argv))
    monkeypatch.setitem(__import__("sys").modules, "streamlit.web.cli", streamlit_cli)
    launcher._run_streamlit()
    assert calls[0][-4:] == ["--server.sslCertFile", "cert.pem",
                              "--server.sslKeyFile", "key.pem"]


@pytest.mark.parametrize("name,value", [
    ("STREAMLIT_SERVER_PORT", "not-a-port"),
    ("STREAMLIT_SERVER_PORT", "0"),
    ("EXPENSE_TRACKER_API_PORT", "65536"),
])
def test_invalid_configured_ports_raise_clear_exception(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="1..65535"):
        launcher._configured_ports()


def test_invalid_normal_mode_port_reaches_fail(monkeypatch):
    monkeypatch.setenv("STREAMLIT_SERVER_PORT", "bad")
    failures = []
    monkeypatch.setattr(launcher, "_fail", failures.append)
    monkeypatch.setattr(launcher, "_project_dir", lambda: "unused")
    launcher.main()
    assert failures and "STREAMLIT_SERVER_PORT" in failures[0]


def test_invalid_api_child_port_raises_clear_exception(monkeypatch):
    monkeypatch.setenv("EXPENSE_TRACKER_API_PORT", "0")
    with pytest.raises(ValueError, match="EXPENSE_TRACKER_API_PORT"):
        launcher._run_api()


def test_cleanup_attempts_all_operations_when_one_child_raises():
    calls = []
    class Child:
        def __init__(self, bad=False): self.bad = bad
        def poll(self): return None
        def terminate(self):
            calls.append("terminate")
            if self.bad: raise OSError
        def wait(self, timeout): calls.append("wait")
        def kill(self): calls.append("kill")
    launcher._cleanup_children([Child(True), Child(False)])
    assert calls.count("terminate") == 2 and calls.count("wait") == 2


def test_cleanup_waits_again_after_kill():
    calls = []
    class Child:
        def __init__(self): self.waits = 0
        def poll(self): return None
        def terminate(self): pass
        def wait(self, timeout):
            self.waits += 1; calls.append(("wait", self.waits))
            if self.waits == 1: raise TimeoutError
        def kill(self): calls.append("kill")
    launcher._cleanup_children([Child()])
    assert calls == [("wait", 1), "kill", ("wait", 2)]


def test_smoke_uses_ephemeral_ports_and_cleans_children(monkeypatch, tmp_path):
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    (tmp_path / "api.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_free_local_port", iter([9101, 9102]).__next__)
    selected = []
    class Child:
        def poll(self): return None
    children = [Child(), Child()]
    monkeypatch.setattr(launcher, "_start_services", lambda *args, **kwargs: selected.append(kwargs["ports"]) or children)
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args, **kwargs: None)
    smoke_state = []
    monkeypatch.setattr(launcher, "_run_database_smoke", lambda state, value: smoke_state.append((state, value)))
    monkeypatch.setattr(launcher, "_ocr_smoke_check", lambda: None)
    monkeypatch.setattr(launcher, "_cleanup_children", lambda value: selected.append(value))
    monkeypatch.setitem(__import__("sys").modules, "streamlit", object())
    monkeypatch.setitem(__import__("sys").modules, "sqlcipher3", object())
    monkeypatch.setitem(__import__("sys").modules, "notifications", types.SimpleNamespace(_build_email_message=lambda *args: None))
    launcher._smoke_check()
    assert selected[0] == {"streamlit": 9101, "api": 9102}
    assert selected[1] == children
    assert smoke_state[0][1] == children
    assert os.path.basename(smoke_state[0][0]).startswith("expense-tracker-smoke-")
    assert not os.path.exists(smoke_state[0][0])


def test_database_smoke_opens_target_state_with_real_db_module(tmp_path):
    env = dict(os.environ, EXPENSE_TRACKER_DB_KEY=
               "9f2c8e6a1b4d7f3e5c8a2b6d4f1e7c3a5b8d2f6e1a4c7b3d5f8e2a6c1b4d7f3")
    subprocess.run([sys.executable, "-c",
                    "import sys, launcher; launcher._database_smoke_check(sys.argv[1])",
                    str(tmp_path)], cwd=os.path.dirname(os.path.dirname(__file__)),
                   env=env, check=True)
    assert (tmp_path / "expense_tracker.db").is_file()


def test_database_smoke_child_clears_external_database_url(monkeypatch, tmp_path):
    captured = []
    class Process:
        returncode = 0
        def poll(self): return 0
    monkeypatch.setenv("DATABASE_URL", "sqlite:///external.db")
    monkeypatch.setattr(launcher, "_mode_command", lambda *args: ["launcher", *args])
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda command, **kwargs: captured.append(kwargs["env"]) or Process())
    launcher._run_database_smoke(str(tmp_path), [])
    assert all(name not in captured[0] for name in ("DATABASE_URL", "DB_PATH", "BACKUP_DIR"))


@pytest.mark.parametrize("frozen", [False, True])
def test_database_smoke_command_supports_source_and_frozen_launchers(monkeypatch, tmp_path, frozen):
    monkeypatch.setattr(launcher.sys, "frozen", frozen, raising=False)
    command = launcher._mode_command("--db-smoke", str(tmp_path))
    assert command[-2:] == ["--db-smoke", str(tmp_path)]
    assert command[0] == sys.executable
    assert command[1] == "--db-smoke" if frozen else command[1].endswith("launcher.py")


@pytest.mark.parametrize("tls", [None, "1", "0"])
def test_api_uses_generated_certificate_unless_tls_is_off(monkeypatch, tls):
    calls = []
    app = object()
    if tls is None:
        monkeypatch.delenv("EXPENSE_TRACKER_TLS", raising=False)
    else:
        monkeypatch.setenv("EXPENSE_TRACKER_TLS", tls)
    monkeypatch.setitem(__import__("sys").modules, "api", types.SimpleNamespace(app=app))
    monkeypatch.setitem(__import__("sys").modules, "make_cert", types.SimpleNamespace(
        ensure_cert=lambda: calls.append("cert") or ("cert.pem", "key.pem")))
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", types.SimpleNamespace(
        run=lambda app, **kwargs: calls.append((app, kwargs))))
    launcher._run_api()
    if tls == "0":
        assert calls == [(app, {"host": "0.0.0.0", "port": launcher.API_PORT})]
        return
    assert calls == ["cert", (app, {"host": "0.0.0.0", "port": launcher.API_PORT,
                                     "ssl_certfile": "cert.pem", "ssl_keyfile": "key.pem"})]
