import json
import types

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
    assert not launcher._acquire_instance_guard({"streamlit": 1, "api": 2})
    assert opened == ["http://localhost:8501"]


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


def test_missing_metadata_and_healthy_endpoint_fail_safe(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))
    monkeypatch.setattr(launcher, "_release_mutex", lambda handle, owned=False: None)
    with pytest.raises(RuntimeError, match="metadata"):
        launcher._acquire_instance_guard({"streamlit": 8501})

    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), False))
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)
    monkeypatch.setattr(launcher, "_port_available", lambda port: True)
    with pytest.raises(RuntimeError, match="healthy"):
        launcher._acquire_instance_guard({"streamlit": 8501})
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


def test_health_wait_detects_child_exit(monkeypatch):
    monkeypatch.setattr(launcher.time, "monotonic", lambda: 0)
    class Child:
        def poll(self): return 1
    with pytest.raises(RuntimeError, match="exited"):
        launcher._wait_for_health(lambda port: False, 8501, children=[Child()])


def test_health_wait_times_out(monkeypatch):
    now = iter((0, 2))
    monkeypatch.setattr(launcher.time, "monotonic", lambda: next(now))
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)
    with pytest.raises(TimeoutError, match="8501"):
        launcher._wait_for_health(lambda port: False, 8501, timeout=1)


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
        def read(self): return b'{"status":"ok","protocol_version":3}'
    monkeypatch.setattr(launcher.urllib.request, "urlopen", lambda *args, **kwargs: Response())
    assert launcher._api_healthy(8502)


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
    monkeypatch.setattr(launcher, "_prepare_state", lambda project: str(tmp_path))
    monkeypatch.setattr(launcher, "_free_local_port", iter([9101, 9102]).__next__)
    selected = []
    children = [object(), object()]
    monkeypatch.setattr(launcher, "_start_services", lambda *args, **kwargs: selected.append(kwargs["ports"]) or children)
    monkeypatch.setattr(launcher, "_wait_for_health", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_ocr_smoke_check", lambda: None)
    monkeypatch.setattr(launcher, "_cleanup_children", lambda value: selected.append(value))
    monkeypatch.setitem(__import__("sys").modules, "streamlit", object())
    monkeypatch.setitem(__import__("sys").modules, "sqlcipher3", object())
    monkeypatch.setitem(__import__("sys").modules, "notifications", types.SimpleNamespace(_build_email_message=lambda *args: None))
    launcher._smoke_check()
    assert selected[0] == {"streamlit": 9101, "api": 9102}
    assert selected[1] == children


def test_api_tls_uses_generated_certificate(monkeypatch):
    calls = []
    app = object()
    monkeypatch.setenv("EXPENSE_TRACKER_TLS", "1")
    monkeypatch.setitem(__import__("sys").modules, "api", types.SimpleNamespace(app=app))
    monkeypatch.setitem(__import__("sys").modules, "make_cert", types.SimpleNamespace(
        ensure_cert=lambda: calls.append("cert") or ("cert.pem", "key.pem")))
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", types.SimpleNamespace(
        run=lambda app, **kwargs: calls.append((app, kwargs))))
    launcher._run_api()
    assert calls == ["cert", (app, {"host": "0.0.0.0", "port": launcher.API_PORT,
                                     "ssl_certfile": "cert.pem", "ssl_keyfile": "key.pem"})]
