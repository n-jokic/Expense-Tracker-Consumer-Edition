"""
PKG-01 regression tests — packaged-build sanity gate and bundle layout.

The exe itself cannot be executed on every dev host (Windows Application
Control blocks freshly built unsigned binaries), so these tests verify what
the smoke check guarantees by calling its logic directly, and audit the
built bundle's contents when a build exists.
"""

import importlib.util
import os
import sys

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="module")
def launcher():
    spec = importlib.util.spec_from_file_location(
        "launcher_under_test", os.path.join(REPO, "launcher.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_smoke_passes_on_source_tree(launcher, monkeypatch, tmp_path):
    """The sync API, the database, every desktop route and OCR work, also when
    the optional llama_cpp runtime is NOT installed (PKG-01)."""
    (tmp_path / "api.py").write_text("")  # the child runs the real one
    ui = tmp_path / "desktop_ui" / "dist"
    ui.mkdir(parents=True)
    (ui / "index.html").write_text("")
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    launcher._smoke_check()          # must not raise


def test_smoke_requires_the_desktop_pages(launcher, monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_project_dir", lambda: str(tmp_path))
    with pytest.raises(RuntimeError, match="desktop_ui"):
        launcher._smoke_check()


def test_work_smoke_reads_a_statement_and_a_receipt_and_exports_a_workbook():
    """The Windows package check runs the same with the built program."""
    from tools import package_check
    package_check.check([sys.executable, os.path.join(REPO, "launcher.py")])


def test_bundled_first_party_packages_present():
    """When a PyInstaller build exists, every first-party package must be
    shipped as loose files (many imports happen inside functions)."""
    internal = os.path.join(REPO, "dist", "ExpenseTracker", "_internal")
    if not os.path.isdir(internal):
        pytest.skip("no PyInstaller build present (run ExpenseTracker.spec)")
    for entry in ("api.py", "server", "desktop_ui/dist", "services", "ai", "ingestion", "ml",
                  "domain", "ui", "infra"):
        assert os.path.exists(os.path.join(internal, entry)), \
            f"packaged bundle is missing {entry}"
    # spot-check modules landed by this contract
    for rel in ("domain/validation.py", "services/purchase_commands.py",
                "ai/charts.py", "ingestion/receipt/line_item_extractor.py"):
        assert os.path.isfile(os.path.join(internal, *rel.split("/")))
