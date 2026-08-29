import logging
import json

import pytest
import uvicorn

import launcher


def _instance_file(monkeypatch, tmp_path, pid=1234, version="1.2.1"):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    (tmp_path / launcher.INSTANCE_METADATA).write_text(json.dumps({
        "pid": pid, "version": version, "ports": {"streamlit": 8501, "api": 8502}
    }), encoding="utf-8")


def test_same_version_second_launch_opens_owned_app(monkeypatch, tmp_path):
    _instance_file(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)
    monkeypatch.setattr(launcher, "_owned_launcher", lambda pid: True)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))

    assert launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502}) is False
    assert opened == ["http://localhost:8501"]


def test_older_version_is_closed_only_after_ownership_check(monkeypatch, tmp_path):
    _instance_file(monkeypatch, tmp_path, version="1.2.0")
    monkeypatch.setattr(launcher, "_owned_launcher", lambda pid: True)
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: False)
    closed = []
    monkeypatch.setattr(launcher, "_terminate_owned_launcher", lambda pid: closed.append(pid) or True)
    states = iter(((object(), True), (object(), False)))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: next(states))

    assert launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502}) is True
    assert closed == [1234]
    launcher._release_instance_guard()


def test_unknown_owner_fails_safe_during_upgrade(monkeypatch, tmp_path):
    _instance_file(monkeypatch, tmp_path, version="1.2.0")
    monkeypatch.setattr(launcher, "_owned_launcher", lambda pid: False)
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), True))

    with pytest.raises(RuntimeError, match="ownership"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})


def test_free_mutex_with_missing_metadata_and_occupied_port_fails_safe(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    monkeypatch.setattr(launcher, "_create_mutex", lambda name: (object(), False))
    monkeypatch.setattr(launcher, "_server_healthy", lambda port: True)

    with pytest.raises(RuntimeError, match="unowned"):
        launcher._acquire_instance_guard({"streamlit": 8501, "api": 8502})


def test_foreign_same_named_executable_is_not_owned(monkeypatch):
    monkeypatch.setattr(launcher, "_process_image", lambda pid: r"C:\Other\ExpenseTracker.exe")
    monkeypatch.setattr(launcher.sys, "executable", r"C:\ExpenseTracker\ExpenseTracker.exe")
    assert not launcher._owned_launcher(1234)


def test_upgrade_termination_uses_validated_process_tree(monkeypatch):
    monkeypatch.setattr(launcher, "_owned_launcher", lambda pid: True)
    calls = []

    class Result:
        returncode = 0

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return Result()

    assert launcher._terminate_owned_launcher(1234, run=run)
    assert calls[0][0] == ["taskkill", "/PID", "1234", "/T", "/F"]


def test_cleanup_children_terminates_and_waits():
    class Child:
        def __init__(self):
            self.actions = []
        def poll(self):
            return None
        def terminate(self):
            self.actions.append("terminate")
        def wait(self, timeout):
            self.actions.append(("wait", timeout))

    child = Child()
    launcher._cleanup_children([child])
    assert child.actions == ["terminate", ("wait", 5)]


def test_wait_for_health_times_out(monkeypatch):
    now = iter((0, 2))
    monkeypatch.setattr(launcher.time, "monotonic", lambda: next(now))
    monkeypatch.setattr(launcher.time, "sleep", lambda interval: None)
    with pytest.raises(TimeoutError, match="8501"):
        launcher._wait_for_health(lambda port: False, 8501, timeout=1)


def test_service_children_receive_selected_ports(monkeypatch, tmp_path):
    (tmp_path / "api.py").write_text("", encoding="utf-8")
    seen = []

    class Child:
        def poll(self):
            return 0

    monkeypatch.setattr(launcher, "_mode_command", lambda mode: [mode])
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda command, **kwargs: seen.append((command, kwargs["env"])) or Child())
    children = launcher._start_services(str(tmp_path), str(tmp_path), force=True,
                                        ports={"streamlit": 9101, "api": 9102})
    assert len(children) == 2
    assert {env["EXPENSE_TRACKER_STREAMLIT_PORT"] for _, env in seen} == {"9101"}
    assert {env["EXPENSE_TRACKER_API_PORT"] for _, env in seen} == {"9102"}


def test_supervisor_has_non_blocking_test_path(monkeypatch):
    called = []
    monkeypatch.setattr(launcher.time, "sleep", lambda _: called.append(True))
    launcher._supervise_children([], wait=False)
    assert called == []


def test_source_owner_requires_launcher_command_line(monkeypatch):
    monkeypatch.setattr(launcher, "_process_image", lambda pid: r"C:\Python\python.exe")
    monkeypatch.setattr(launcher, "__file__", r"C:\ExpenseTracker\launcher.py")
    monkeypatch.setattr(launcher.sys, "executable", r"C:\Python\python.exe")
    monkeypatch.setattr(launcher, "_process_command_line",
                        lambda pid: r'python.exe C:\ExpenseTracker\launcher.py')
    assert launcher._owned_launcher(1234)
    monkeypatch.setattr(launcher, "_process_command_line", lambda pid: "python.exe other.py")
    assert not launcher._owned_launcher(1234)


def test_streamlit_startup_disables_development_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    import streamlit.config as config
    import streamlit.web.cli as cli
    old_argv = launcher.sys.argv
    old_options = config._config_options
    old_main_script_path = config._main_script_path

    monkeypatch.setattr(
        config._config_options_template["global.developmentMode"],
        "_get_val_func",
        lambda: True,
    )
    captured = {}

    def fake_main_run(file, args=None, flag_options=None):
        cli.bootstrap.load_config_options(flag_options=flag_options or {})
        captured["file"] = file
        captured["flags"] = flag_options

    monkeypatch.setattr(cli, "_main_run", fake_main_run)

    try:
        with pytest.raises(SystemExit) as exit_info:
            launcher._run_streamlit()
        assert exit_info.value.code == 0

        assert captured["file"] == str(tmp_path / "app.py")
        assert captured["flags"]["global_developmentMode"] is False
    finally:
        launcher.sys.argv = old_argv
        config._config_options = old_options
        config._main_script_path = old_main_script_path


def test_api_startup_logs_to_rotating_file_without_stdio(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher.sys, "stdout", None)
    monkeypatch.setattr(launcher.sys, "stderr", None)
    monkeypatch.setattr(launcher, "_state_dir", lambda: str(tmp_path))
    loggers = [logging.getLogger(name) for name in ("uvicorn", "uvicorn.error", "uvicorn.access")]
    old_logger_state = [(logger, logger.handlers[:], logger.level, logger.propagate) for logger in loggers]

    def fake_uvicorn_run(app, **kwargs):
        uvicorn.Config(app, **kwargs)
        logger = logging.getLogger("uvicorn")
        logger.info("windowed diagnostic")
        for handler in logger.handlers:
            handler.flush()

    monkeypatch.setattr("uvicorn.run", fake_uvicorn_run)

    try:
        launcher._run_api()
        assert "windowed diagnostic" in (tmp_path / "api.log").read_text(encoding="utf-8")
    finally:
        for logger, handlers, level, propagate in old_logger_state:
            for handler in logger.handlers:
                if handler not in handlers:
                    handler.close()
            logger.handlers = handlers
            logger.setLevel(level)
            logger.propagate = propagate
