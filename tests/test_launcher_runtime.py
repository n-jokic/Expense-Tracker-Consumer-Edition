import logging

import pytest
import uvicorn

import launcher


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
