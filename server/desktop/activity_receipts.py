"""Receipt-review backend for the desktop web API (OCR analyze + item save).

Route layer only, mirroring server/desktop/activity_mutations.py conventions:

* POST /activity/receipts/analyze — multipart image →
  ingestion.receipt.service.analyze_receipt (pure, NO DB write) +
  line-item extraction/reconciliation. No idempotency key: nothing mutates.
* POST /activity/receipts/items — reviewed line rows → the SERVICE-OWNED
  atomic save services.commands.save_receipt_items (validates ALL items
  before ANY write, ONE transaction, one BULK_CREATE audit group with
  source="receipt_review"), wrapped by the service-layer
  services.receipt_commands.save_receipt_items_idempotent, which owns the
  ENTIRE durable idempotency lifecycle (claim, replay, result caching,
  release). This route module holds no sessions and no ORM references.

Parity notes vs. the legacy Streamlit review (app_pages/log_expense.py):
* amount_eur is ALWAYS computed server-side via domain.money.to_eur — a
  client-provided amount_eur would never be trusted (there is none in the
  request contract on purpose).
* save_receipt_items applies batch-level date/currency/category (one receipt
  = one batch), so items must agree on those; the request model enforces it
  instead of silently taking the first row's values.
* save_receipt_items offers no undo_token, so the save response has none —
  that parity gap is deliberate (legacy had none either).
* default_currency falls back to the user setting then EUR, exactly like
  log_expense's scan-time derivation.
* The item cap (100) is an API transport bound only — legacy had none; 100
  keeps affected_ids response validation safe after the write commits.
* source_total is the stated receipt total in the BATCH currency (legacy
  live_mismatch parity: rows vs printed total, receipt-currency semantics).
  The server converts it with the SAME rates as the rows for the guard and
  passes the EUR value to save_receipt_items, so its audit details and row
  notes stay EUR (its source_total_eur parameter).
"""

from __future__ import annotations

from datetime import date as Date
from typing import Any, Callable

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator

from domain.errors import error_responses as _error_responses
from domain.money import SUPPORTED_CURRENCIES, get_rates, to_eur
from ingestion.receipt import service as _receipt_service
from ingestion.receipt.confidence import LOW_CONF
from ingestion.receipt.line_item_extractor import (
    EUR_TOLERANCE, extract_line_items, reconcile)
from services import receipt_commands
from services.day_rates import latest_rate_note, rates_of_day
from .contracts import ErrorResponse

_ERROR_RESPONSES = _error_responses(
    400, 401, 403, 404, 405, 409, 413, 415, 422, 500, 503)

_MAX_RECEIPT_BYTES = 20 * 1024 * 1024
_ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg"}
_MAX_ITEMS = 100  # transport bound; legacy had no cap, 100 covers receipts
_RAW_TEXT_LIMIT = 500


# ── Request/response contracts ───────────────────────────────────────────────

class ReceiptItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str = Field(min_length=1, max_length=240)
    amount: float = Field(gt=0, le=1_000_000)
    currency: str | None = Field(default=None, min_length=1, max_length=12)
    date: Date | None = None
    category: str = Field(default="Other", max_length=80)
    subcategory: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=1000)


class ReceiptItemsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    items: list[ReceiptItemIn] = Field(min_length=1, max_length=_MAX_ITEMS)
    # Stated receipt total in the BATCH currency (legacy parity: log_expense
    # compares row sums vs the printed total pre-EUR-conversion). Converted
    # server-side with the SAME rates as the rows, so the guard is
    # currency-neutral; audit/notes keep the EUR value.
    source_total: float | None = Field(default=None, gt=0)
    override_total_mismatch: bool = False

    @model_validator(mode="after")
    def one_receipt_one_batch(self) -> "ReceiptItemsRequest":
        """save_receipt_items writes ONE batch (date/currency/category are
        batch-level); require agreement instead of silently dropping
        per-item values."""
        batch_keys = {
            (it.date, (it.currency or "").strip().upper() or None,
             it.category.strip(), it.subcategory.strip(), it.notes.strip())
            for it in self.items
        }
        if len(batch_keys) > 1:
            raise ValueError(
                "all items must share one date, currency, category, "
                "subcategory and notes (one receipt = one batch)")
        return self


class ReceiptFieldOut(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    value: Any | None = None
    confidence: float = Field(default=0.0, allow_inf_nan=False)
    alternatives: list[Any] = Field(default_factory=list)
    missing: bool = True


class ReceiptFields(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    date: ReceiptFieldOut
    amount: ReceiptFieldOut
    description: ReceiptFieldOut
    category: ReceiptFieldOut
    subcategory: ReceiptFieldOut
    currency: ReceiptFieldOut
    notes: ReceiptFieldOut


class ReceiptLineItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    description: str
    qty: int = Field(ge=1, le=999)
    unit_price: float | None = Field(default=None, allow_inf_nan=False)
    line_total: float


class ReceiptAnalyzeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    ok: bool
    engine: str
    fallback_code: str | None = None
    fields: ReceiptFields
    line_items: list[ReceiptLineItemOut] = Field(default_factory=list)
    total_stated: float | None = None
    reconcile_delta: float | None = None
    raw_text: str = ""
    warnings: list[str] = Field(default_factory=list)


class ReceiptSaveResponse(BaseModel):
    """No undo_token by design — save_receipt_items offers none (parity)."""

    model_config = ConfigDict(extra="forbid")

    changed: bool
    revision: int | None = None
    affected_ids: list[str] = Field(default_factory=list, max_length=100)
    message: str | None = None


# ── Analyze plumbing ─────────────────────────────────────────────────────────

def _run_analyze(image_bytes: bytes, expenses_df, *, user_id: int,
                 default_currency: str) -> dict:
    """Module-level wrapper so tests can stub OCR deterministically; wired
    to the pure ingestion service (no DB write happens here)."""
    return _receipt_service.analyze_receipt(
        image_bytes, expenses_df, user_id=user_id,
        default_currency=default_currency)


def _user_default_currency(user_id: int) -> str:
    """E6 scan-time fallback currency — mirror log_expense's derivation."""
    try:
        settings = _user_settings(user_id) or {}
    except Exception:
        settings = {}
    return (str(settings.get("default_currency") or "").strip().upper()
            or "EUR")


def _user_settings(user_id: int) -> dict:
    from db import get_settings
    return get_settings(user_id)


def _candidate(receipt_result, field: str):
    return getattr(receipt_result, field, None) if receipt_result else None


def _field_out(candidate, fallback_value: Any = None) -> ReceiptFieldOut:
    value = getattr(candidate, "value", None)
    if value is None:
        value = fallback_value
    confidence = float(getattr(candidate, "confidence", 0.0) or 0.0)
    return ReceiptFieldOut(value=value, confidence=round(confidence, 4),
                           missing=value is None)


def _alternatives(receipt_result, field: str) -> list[Any]:
    alts = (getattr(receipt_result, "alternatives", None) or {}).get(field, [])
    return [getattr(cand, "value", None) for cand in alts]


def _analyze_response(result: dict, default_currency: str
                      ) -> ReceiptAnalyzeResponse:
    receipt_result = result.get("receipt_result")
    document = result.get("document") or getattr(
        receipt_result, "document", None)
    engine = str(getattr(document, "engine", "") or "unknown")

    total_cand = _candidate(receipt_result, "total")
    amount = _field_out(total_cand, result.get("amount"))
    description = _field_out(_candidate(receipt_result, "merchant"),
                             result.get("merchant"))
    category_value = result.get("category")
    subcategory_value = result.get("subcategory") or ""
    currency = _field_out(_candidate(receipt_result, "currency"))
    fields = ReceiptFields(
        date=_field_out(_candidate(receipt_result, "date")),
        amount=amount,
        description=description,
        category=ReceiptFieldOut(
            value=category_value, missing=category_value is None,
            confidence=round(float(result.get("confidence") or 0.0), 4)),
        subcategory=ReceiptFieldOut(
            value=subcategory_value, missing=not subcategory_value),
        currency=currency,
        notes=ReceiptFieldOut(value="", missing=True),
    )
    for field_name, field in (("total", fields.amount),
                              ("merchant", fields.description),
                              ("date", fields.date),
                              ("currency", fields.currency)):
        field.alternatives = _alternatives(receipt_result, field_name)

    warnings: list[str] = []
    if result.get("fallback_code"):
        warnings.append("OCR fallback used — please check the extracted "
                        "details carefully.")
    doc_conf = float(getattr(document, "mean_confidence", 0.0) or 0.0)
    if 0 < doc_conf < LOW_CONF:
        warnings.append(f"Scan confidence is low ({doc_conf:.0%}) — check "
                        "every row before importing.")
    if fields.amount.missing:
        warnings.append("No readable total — enter the amount manually.")
    if fields.description.missing:
        warnings.append("No readable merchant — enter a description.")
    if fields.date.missing:
        warnings.append("No readable date — enter the date manually.")
    currency_cand = _candidate(receipt_result, "currency")
    currency_reasons = list(getattr(currency_cand, "reasons", None) or [])
    if currency_cand is None or (
            float(getattr(currency_cand, "confidence", 0.0) or 0.0) < LOW_CONF
            or any("fallback" in str(reason).lower()
                   for reason in currency_reasons)):
        warnings.append(f"Assumed {default_currency} — not found on receipt")

    items = extract_line_items(result.get("text"))
    stated = result.get("amount")
    stated_total = float(stated) if stated is not None else None
    rec = reconcile(items, stated_total)
    if items and stated_total is not None and not rec["ok"]:
        warnings.append(
            f"The item rows sum to {rec['items_total']:.2f} but the receipt "
            f"says {stated_total:.2f} (difference {rec['delta']:+.2f}). "
            "Accept, edit or reject each row before importing.")

    warnings += [
        f"{item['description']}: {item['line_total']:.2f} can also be "
        f"{item['other_total']:.2f}. Check this row."
        for item in items if "other_total" in item]

    line_items = [ReceiptLineItemOut(
        description=str(item["description"]),
        qty=int(item.get("quantity") or 1),
        unit_price=(float(item["unit_price"])
                    if item.get("unit_price") is not None else None),
        line_total=float(item["line_total"]),
    ) for item in items]

    return ReceiptAnalyzeResponse(
        ok=bool(result.get("ok")),
        engine=engine,
        fallback_code=result.get("fallback_code"),
        fields=fields,
        line_items=line_items,
        total_stated=stated_total,
        reconcile_delta=rec["delta"],
        raw_text=str(result.get("text") or "")[:_RAW_TEXT_LIMIT],
        warnings=warnings,
    )


# ── Routes ───────────────────────────────────────────────────────────────────
# (The durable idempotency lifecycle for the items save lives entirely in
# services/receipt_commands.py — this module holds no sessions and no ORM.)

def _save_response(outcome, note: str | None = None) -> ReceiptSaveResponse:
    return ReceiptSaveResponse(
        changed=outcome.changed,
        revision=outcome.revision,
        affected_ids=list(outcome.affected_ids),
        message=" ".join(filter(None, (
            f"Saved {len(outcome.affected_ids)} items from this receipt.",
            note))))

def register_activity_receipt_routes(
        api,
        web_current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
) -> None:
    router = APIRouter(prefix="/api/web/v1")

    @router.post("/activity/receipts/analyze",
                 response_model=ReceiptAnalyzeResponse,
                 responses=_ERROR_RESPONSES)
    def analyze_receipt(
        image: UploadFile = File(...),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> ReceiptAnalyzeResponse:
        # Sync route: OCR runs seconds on the caller's thread (never the
        # event loop). Read one byte past the cap so oversized uploads are
        # rejected before they are fully buffered (mirror activity_import).
        uid = int(user["user_id"])
        if (image.content_type or "") not in _ALLOWED_IMAGE_TYPES:
            raise HTTPException(status_code=415, detail={
                "code": "RECEIPT_UNSUPPORTED_TYPE",
                "message": "Only PNG or JPEG receipt images are supported."})
        data = image.file.read(_MAX_RECEIPT_BYTES + 1)
        try:
            if len(data) > _MAX_RECEIPT_BYTES:
                raise HTTPException(status_code=413, detail={
                    "code": "RECEIPT_TOO_LARGE",
                    "message": "Receipt images are limited to 20 MB."})
            if not data:
                raise HTTPException(status_code=400, detail={
                    "code": "INVALID_IMAGE",
                    "message": "The uploaded receipt image is empty."})
            default_currency = _user_default_currency(uid)
            from db import get_expenses
            result = _run_analyze(data, get_expenses(uid), user_id=uid,
                                  default_currency=default_currency)
        finally:
            image.file.close()
        reason = result.get("reason")
        if not result.get("ok") and reason == "invalid_image":
            raise HTTPException(status_code=400, detail={
                "code": "INVALID_IMAGE",
                "message": str(result.get("error")
                               or "The image could not be decoded.")})
        if reason in {"ocr_not_installed", "ocr_failed"}:
            raise HTTPException(status_code=503, detail={
                "code": "RECEIPT_OCR_UNAVAILABLE",
                "message": "Receipt OCR is unavailable on this machine.",
                "details": {"reason": reason}})
        return _analyze_response(result, default_currency)

    @router.post("/activity/receipts/items",
                 response_model=ReceiptSaveResponse,
                 responses=_ERROR_RESPONSES)
    def save_receipt_items_route(
        body: ReceiptItemsRequest,
        idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key"),
        user: dict[str, Any] = Depends(require_csrf),
    ) -> ReceiptSaveResponse:
        uid = int(user["user_id"])
        if not idempotency_key:
            # 400: a missing required HEADER, not body validation — mirrors
            # activity_import.py (5A-1) so all mutating routes harmonize.
            raise HTTPException(status_code=400, detail={
                "code": "IDEMPOTENCY_KEY_REQUIRED",
                "message": "An Idempotency-Key header is required to save "
                           "receipt items."})

        items_payload = {
            "items": [item.model_dump() for item in body.items],
            # CLIENT payload only — source_total raw in the batch currency,
            # NEVER a computed EUR value, so FX drift keeps a retry a replay.
            "source_total": body.source_total,
            "override_total_mismatch": body.override_total_mismatch,
        }
        # Replay/key-reuse decisions come BEFORE payload validation (the
        # service owns the idempotency lifecycle): a committed retry replays
        # even if today's FX or validation state moved on.
        try:
            replayed = receipt_commands.pre_validation_replay(
                uid, items_payload, idempotency_key)
        except receipt_commands.ReceiptSaveRejected as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc
        batch = body.items[0]
        entry_date = batch.date or Date.today()
        currency = (batch.currency
                    or _user_default_currency(uid)).strip().upper()
        note = latest_rate_note(currency, entry_date)
        if replayed is not None:
            return _save_response(replayed, note)

        # Server-side FX truth — never trust a client-computed amount_eur.
        rates = {**get_rates(_user_settings(uid)), **rates_of_day(entry_date)}
        if currency not in SUPPORTED_CURRENCIES:
            raise HTTPException(status_code=422, detail={
                "code": "UNSUPPORTED_CURRENCY",
                "message": f"Currency {currency!r} is not supported.",
                "details": {"currency": currency}})
        item_rows = [{"description": item.description.strip(),
                      # native amount + server-computed EUR: save_receipt_items
                      # stores amount/currency/amount_eur as a CONSISTENT
                      # triple (currency is the agreed batch currency)
                      "amount": float(item.amount),
                      "amount_eur": to_eur(float(item.amount), currency,
                                           rates)}
                     for item in body.items]

        # Legacy live-sum mismatch guard (parity with log_expense's
        # live_mismatch): the stated total arrives in the BATCH currency and
        # is converted with the SAME rates as the rows, so the comparison is
        # receipt-currency semantics pre-EUR (identical math for a single
        # shared rate). The audit/notes keep the EUR value.
        computed_total = round(sum(row["amount_eur"] for row in item_rows), 2)
        source_total_eur_computed = (
            to_eur(float(body.source_total), currency, rates)
            if body.source_total is not None else None)
        if (source_total_eur_computed is not None
                and not body.override_total_mismatch):
            delta = round(source_total_eur_computed - computed_total, 2)
            if abs(delta) > EUR_TOLERANCE:
                raise HTTPException(status_code=422, detail={
                    "code": "RECEIPT_TOTAL_MISMATCH",
                    "message": f"The item rows sum to {computed_total:.2f} "
                               f"but the receipt says "
                               f"{source_total_eur_computed:.2f} "
                               f"(converted at the same rates as the rows).",
                    "details": {"delta": delta,
                                "computed_total_eur": computed_total,
                                "source_total_eur":
                                    source_total_eur_computed}})

        # The service owns the ENTIRE idempotency lifecycle: the durable
        # claim, replay, result caching and release-on-failure all live in
        # services/receipt_commands.py.
        try:
            outcome = receipt_commands.save_receipt_items_idempotent(
                uid, items_payload, idempotency_key,
                item_rows=item_rows,
                entry_date=entry_date,
                currency=currency,
                category=batch.category,
                subcategory=batch.subcategory,
                notes=batch.notes,
                source_total_eur=source_total_eur_computed,
                merchant=(batch.notes or "").strip() or None)
        except receipt_commands.ReceiptSaveRejected as exc:
            raise HTTPException(status_code=exc.status,
                                detail=exc.detail) from exc

        return _save_response(outcome, note)

    api.include_router(router)
