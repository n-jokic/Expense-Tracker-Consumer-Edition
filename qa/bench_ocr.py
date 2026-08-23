"""Run the app's local receipt OCR against the committed fixture corpus."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from time import perf_counter

from ingestion.receipt.confidence import is_low_confidence, was_wrong_but_high_confidence
from ingestion.receipt.line_item_extractor import extract_line_items, reconcile
from ingestion.receipt.service import _CACHE, analyze_receipt


FIELDS = ("merchant", "total", "date", "currency")


def _same(field, actual, expected):
    if actual is None or expected is None:
        return actual is expected
    if field == "merchant":
        return " ".join(str(actual).casefold().split()) == " ".join(str(expected).casefold().split())
    if field == "currency":
        return str(actual).upper() == str(expected).upper()
    if field == "total":
        return abs(float(actual) - float(expected)) <= .01
    return str(actual) == str(expected)


def summarize(cases: list[dict]) -> dict:
    hits = {field: 0 for field in FIELDS}
    all_hits = low_confidence_hits = wrong_high_confidence = reconciled = 0
    latencies = []
    engines = set()
    models = set()
    for case in cases:
        expected, result = case["expected"], case["result"]
        receipt = result["receipt_result"]
        matched = True
        for field in FIELDS:
            candidate = getattr(receipt, field)
            actual = candidate.value if candidate else None
            hit = _same(field, actual, expected[field])
            hits[field] += int(hit)
            matched = matched and hit
        all_hits += int(matched)
        low_confidence_hits += int(is_low_confidence(receipt) == bool(expected.get("low_confidence", False)))
        wrong_high_confidence += int(was_wrong_but_high_confidence(receipt, expected))
        items = extract_line_items(str(result.get("text") or ""))
        reconciled += int(bool(items) and reconcile(items, expected["total"])["ok"] == expected["reconciles"])
        latencies.append(float(case["latency_ms"]))
        engines.add(str(result["document"].engine or "unknown"))
        models.add(str(result["document"].model_version or "unknown"))
    count = len(cases)
    ordered = sorted(latencies)
    percentile = lambda value: ordered[max(0, math.ceil(value * count) - 1)] if ordered else 0.0
    return {
        **{f"{field}_accuracy": hits[field] / count if count else 0.0 for field in FIELDS},
        "all_critical_fields_accuracy": all_hits / count if count else 0.0,
        "low_confidence_detection_accuracy": low_confidence_hits / count if count else 0.0,
        "wrong_high_confidence_count": wrong_high_confidence,
        "reconciliation_accuracy": reconciled / count if count else 0.0,
        "latency_ms_p50": round(percentile(.5), 2),
        "latency_ms_p95": round(percentile(.95), 2),
        "engines": sorted(engines), "models": sorted(models), "cases": count,
    }


def run(fixture_dir: Path, *, ocr_runner=None, engine_version=None) -> dict:
    manifest = json.loads((fixture_dir / "manifest.json").read_text(encoding="utf-8"))
    cases = []
    for expected in manifest:
        _CACHE.clear()
        started = perf_counter()
        result = analyze_receipt(
            (fixture_dir / expected["image"]).read_bytes(),
            default_currency=expected["currency"], ocr_runner=ocr_runner,
            ocr_engine_version=engine_version)
        cases.append({"expected": expected, "result": result,
                      "latency_ms": (perf_counter() - started) * 1000})
    return summarize(cases)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path,
                        default=Path("tests/fixtures/receipts"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ovis-url",
                        help="Benchmark an OvisOCR2 vLLM server on loopback instead of the default CPU pipeline")
    parser.add_argument("--ovis-model", default="ATH-MaaS/OvisOCR2")
    args = parser.parse_args()
    runner = version = None
    if args.ovis_url:
        from functools import partial
        from ingestion.receipt.ovisocr2_engine import (
            OCR_ENGINE_VERSION, run_ovisocr2)
        runner = partial(run_ovisocr2, endpoint=args.ovis_url,
                         model=args.ovis_model)
        version = OCR_ENGINE_VERSION
    metrics = run(args.fixtures, ocr_runner=runner, engine_version=version)
    text = json.dumps(metrics, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
