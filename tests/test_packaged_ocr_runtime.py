"""Regression coverage for the base-bundle RapidOCR runtime."""

import ast
import importlib.util
import sys
import types
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]


def _spec_packages() -> set[str]:
    tree = ast.parse((REPO / "ExpenseTracker.spec").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.Tuple):
            continue
        if isinstance(node.target, ast.Name) and node.target.id == "package":
            return {item.value for item in node.iter.elts if isinstance(item, ast.Constant)}
    raise AssertionError("ExpenseTracker.spec has no package collection loop")


def test_base_bundle_collects_rapidocr_and_onnxruntime():
    assert {"rapidocr", "onnxruntime"} <= _spec_packages()


def test_ocr_smoke_initializes_real_cached_engine():
    launcher_spec = importlib.util.spec_from_file_location("launcher_under_test", REPO / "launcher.py")
    launcher = importlib.util.module_from_spec(launcher_spec)
    launcher_spec.loader.exec_module(launcher)

    launcher._ocr_smoke_check()


def test_rapidocr_receives_string_model_root_on_windows(monkeypatch):
    engine_spec = importlib.util.spec_from_file_location(
        "rapidocr_engine_under_test", REPO / "ingestion" / "receipt" / "rapidocr_engine.py")
    engine = importlib.util.module_from_spec(engine_spec)
    engine_spec.loader.exec_module(engine)

    received = {}

    class FakeRapidOCR:
        def __init__(self, **kwargs):
            received.update(kwargs)

    fake_rapidocr = types.SimpleNamespace(RapidOCR=FakeRapidOCR)
    monkeypatch.setitem(sys.modules, "rapidocr", fake_rapidocr)

    assert isinstance(engine._get_rapid_engine(), FakeRapidOCR)
    assert isinstance(received["params"]["Global.model_root_dir"], str)
    assert received["params"]["Global.model_root_dir"].endswith("models")


def test_rapidocr_constructor_type_error_is_not_swallowed(monkeypatch):
    engine_spec = importlib.util.spec_from_file_location(
        "rapidocr_engine_under_test", REPO / "ingestion" / "receipt" / "rapidocr_engine.py")
    engine = importlib.util.module_from_spec(engine_spec)
    engine_spec.loader.exec_module(engine)

    calls = 0

    class FakeRapidOCR:
        def __init__(self, params=None):
            nonlocal calls
            calls += 1
            if params is not None:
                raise TypeError("internal constructor failure")

    monkeypatch.setitem(sys.modules, "rapidocr", types.SimpleNamespace(RapidOCR=FakeRapidOCR))

    with pytest.raises(TypeError, match="internal constructor failure"):
        engine._get_rapid_engine()
    assert calls == 1
