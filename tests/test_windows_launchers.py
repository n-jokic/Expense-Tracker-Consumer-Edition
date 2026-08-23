from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_windows_launchers_use_validated_repo_python():
    """Keep the launchers from regressing to a broken/global interpreter."""
    for name in ("build_exe.bat", "run_server.bat", "run_server.ps1"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert ".venv\\Scripts\\python.exe" in source
        assert ".venv-managed\\Scripts\\python.exe" in source
        assert "venv --clear --python 3.12" in source
        assert "activate.bat" not in source.lower()
        assert "activate.ps1" not in source.lower()
        assert ".venv-clean" not in source

    build = (ROOT / "build_exe.bat").read_text(encoding="utf-8")
    server_bat = (ROOT / "run_server.bat").read_text(encoding="utf-8")
    server_ps1 = (ROOT / "run_server.ps1").read_text(encoding="utf-8")
    assert "uv pip install --python" in build
    assert "uv pip install --python" in server_bat
    assert "pip install --python" in server_ps1
    assert '"%PYTHON%" -m streamlit run app.py' in server_bat
    assert "& $python -m streamlit @streamlitArgs" in server_ps1
