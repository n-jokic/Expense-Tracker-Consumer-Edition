"""
ingestion/receipt/rapidocr_engine.py — RapidOCR 3.9.2 wrapper (O3).

Provides run_rapidocr(PIL Image) -> OCRDocument with tokens + confidences.
Raises typed errors when RapidOCR is unavailable or cannot perform inference.
"""

from __future__ import annotations

import inspect
import threading
from pathlib import Path
from typing import Any


class RapidOCRAvailabilityError(RuntimeError):
    """RapidOCR or its runtime is unavailable."""

    code = "rapidocr_unavailable"


class RapidOCRInferenceUnavailableError(RuntimeError):
    """RapidOCR was available but could not perform inference."""

    code = "rapidocr_inference_unavailable"

OCR_ENGINE_VERSION = "rapidocr-3.9.2+pp-ocrv6-small"
_RAPID_CACHE = None  # lazy singleton
_RAPID_LOCK = threading.Lock()


def _get_rapid_engine():
    global _RAPID_CACHE
    if _RAPID_CACHE is False:
        raise RapidOCRAvailabilityError("RapidOCR is unavailable")
    if _RAPID_CACHE is not None:
        return _RAPID_CACHE
    with _RAPID_LOCK:
        if _RAPID_CACHE is False:
            raise RapidOCRAvailabilityError("RapidOCR is unavailable")
        if _RAPID_CACHE is not None:
            return _RAPID_CACHE
        try:
            import rapidocr  # type: ignore
            from rapidocr import RapidOCR  # type: ignore
            package_paths = getattr(rapidocr, "__path__", ())
            package_root = next(iter(package_paths), None)
            if package_root:
                model_root = Path(package_root).resolve() / "models"
            else:
                model_root = Path(getattr(rapidocr, "__file__", __file__)).resolve().parent / "models"
            params = {"Global.model_root_dir": str(model_root)}
        except (ImportError, ModuleNotFoundError) as exc:
            _RAPID_CACHE = False
            raise RapidOCRAvailabilityError("RapidOCR is unavailable") from exc
        try:
            try:
                signature = inspect.signature(RapidOCR)
            except (TypeError, ValueError):
                _RAPID_CACHE = RapidOCR(params=params)
            else:
                try:
                    signature.bind(params=params)
                except TypeError:
                    _RAPID_CACHE = RapidOCR()
                else:
                    _RAPID_CACHE = RapidOCR(params=params)
        except (ImportError, ModuleNotFoundError, FileNotFoundError) as exc:
            _RAPID_CACHE = False
            raise RapidOCRAvailabilityError("RapidOCR is unavailable") from exc
        return _RAPID_CACHE or None


def run_rapidocr(image, stage: str = "pass1"):
    """Run RapidOCR on a PIL Image -> OCRDocument.

    Raises a typed availability or inference error when RapidOCR cannot run.
    """
    from ingestion.receipt.models import OCRDocument, OCRToken
    w, h = (image.size if hasattr(image, "size") else (0, 0))
    engine = _get_rapid_engine()
    try:
        import numpy as np
    except (ImportError, ModuleNotFoundError) as exc:
        raise RapidOCRAvailabilityError("RapidOCR runtime is unavailable") from exc
    arr = np.array(image.convert("RGB"))
    try:
        result = engine(arr)
    except Exception as exc:
        raise RapidOCRInferenceUnavailableError("RapidOCR inference unavailable") from exc
    tokens: list[OCRToken] = []
    confs: list[float] = []
    rec = result
    if isinstance(result, tuple) and len(result) == 2:
        rec = result[0]
    if hasattr(result, "boxes") and hasattr(result, "txts"):
        boxes = result.boxes if result.boxes is not None else ()
        texts = result.txts if result.txts is not None else ()
        scores = result.scores if result.scores is not None else ()
        rec = zip(boxes, texts, scores)
    parsed = []
    if rec is not None:
        for item in rec:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                box, text, score = item[0], item[1], item[2]
            elif isinstance(item, dict):
                box = item.get("box") or item.get("bbox") or []
                text = item.get("text") or ""
                score = float(item.get("score") or item.get("confidence") or 0)
            else:
                continue
            text_s = str(text).strip()
            if not text_s:
                continue
            conf = float(score) if score is not None else 0.0
            confs.append(conf)
            poly = (tuple(tuple(float(c) for c in pt) for pt in box)
                    if box is not None and len(box) else
                    ((0, 0), (0, 0), (0, 0), (0, 0)))
            ys = [point[1] for point in poly]
            center_y = sum(ys) / len(ys) if ys else 0.0
            height = max(ys) - min(ys) if ys else 0.0
            parsed.append((center_y, height, poly, text_s, conf))
    bands: list[tuple[float, float]] = []
    for center_y, height, poly, text_s, conf in parsed:
        line_id = next((index for index, (band_y, band_h) in enumerate(bands)
                        if abs(center_y - band_y) <= max(height, band_h, 1.0) * .45), None)
        if line_id is None:
            line_id = len(bands)
            bands.append((center_y, height))
        tokens.append(OCRToken(text=text_s, confidence=conf, polygon=poly, line_id=line_id))
    mean_conf = float(sum(confs) / len(confs)) if confs else 0.0
    return OCRDocument(tokens=tokens, width=int(w), height=int(h), mean_confidence=mean_conf,
                       engine="RapidOCR", model_version=OCR_ENGINE_VERSION, preprocessing=stage)
