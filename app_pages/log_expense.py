"""
Log expense page: entry form, searchable history with inline editing, trash & restore.
"""

from datetime import date
import hashlib
import math
import re

import pandas as pd
import streamlit as st

import queries as q
from db import add_expense, update_expense, soft_delete_expense, restore_expense, add_recurring
from forecasting import pick_manual_suggestion
from ocr import analyze_receipt
from ingestion.receipt.confidence import LOW_CONF
from app_pages.settings_ai import get_local_ocr_config
from utils import (
    CATEGORIES, CAT_LIST, ALL_SUBCATS, SUPPORTED_CURRENCIES, MAX_AMOUNT,
    fmt, fmt_row, fmt_dual, to_eur, get_currency_symbol,
    safe_error, help_expander, to_excel,
)
from ui.panel import page_kpi_band
from domain.validation import is_valid_amount

user_id = st.session_state.user_id
# #16: the user's editable taxonomy drives every picker on this page
CAT_LIST, CATEGORIES = q.effective_categories(user_id)
DC      = st.session_state.dc
rates   = st.session_state.rates
SYM     = get_currency_symbol(DC)

st.caption("Capture today’s spending, review your history, and keep recurring costs organized.")

_summary_expenses = q.expenses(user_id)
_month_expenses = (_summary_expenses[
    (_summary_expenses["date"].dt.year == date.today().year)
    & (_summary_expenses["date"].dt.month == date.today().month)]
    if not _summary_expenses.empty else _summary_expenses)
page_kpi_band([
    {"label": "Spent this month",
     "value": fmt(float(_month_expenses["amount_eur"].sum())
                  if not _month_expenses.empty else 0.0, DC, rates)},
    {"label": "Transactions", "value": str(len(_summary_expenses))},
])

help_expander("How to log an expense",
              "Choose a category first — the subcategory list will update automatically. "
              "Add a short description so you can search for it later. "
              "Tick 'Recurring' to also save it as a monthly template. "
              "On your phone, use 'Scan a receipt' to photograph the bill — "
              "the app reads it (OCR), guesses the amount/merchant/category, "
              "and you accept, edit, or reject the result.")

# #13: flash rendered after a save-rerun so the history table below re-reads
# the bumped cache instead of showing stale rows.
if (flash := st.session_state.pop("exp_flash", None)):
    if flash[0] == "success":
        st.success(flash[1], icon=":material/check_circle:")
    else:
        st.toast(flash[1], icon=":material/check_circle:")

# ── #26 E5: paste order/shipping email staging ───────────────────────────
with st.expander("Paste an order / shipping email",
                 icon=":material/mark_email_read:"):
    st.caption("Parse a pasted confirmation email into booking candidates — "
               "nothing is saved until you accept an item.")
    _pasted = st.text_area("Email text", height=130, key="mail_paste")
    _imap_row1, _imap_row2 = st.columns([1, 1])
    if st.button("Parse candidates", key="mail_parse_btn",
                 icon=":material/manage_search:",
                 disabled=not (_pasted or "").strip()):
        from services.mail_ingestion import parse_email_text

        st.session_state["mail_candidates"] = parse_email_text(_pasted)
        st.session_state["mail_parsed_once"] = True
        st.rerun()
    # #26 E6: pull UNSEEN order emails from the configured inbox — same
    # staging cards, nothing books automatically.
    from db import get_settings
    from services.mail_poller import is_configured
    if is_configured(get_settings(user_id)):
        if st.button("Fetch unseen from inbox", key="mail_fetch_btn",
                     icon=":material/mark_email_unread:"):
            from services.mail_poller import poll_for_candidates

            _cands, _status = poll_for_candidates(user_id)
            if _cands:
                st.session_state["mail_candidates"] = (
                    st.session_state.get("mail_candidates") or []) + _cands
            elif _status:
                st.caption(_status)
            if _cands:
                st.rerun()
    _mail_cands = st.session_state.get("mail_candidates") or []
    if not _mail_cands and st.session_state.get("mail_parsed_once"):
        st.caption("No amounts found in that text.")
    for _mi, _cand in enumerate(_mail_cands):
        with st.container(border=True):
            _sub = ((" › " + _cand["subcategory"])
                    if _cand.get("subcategory") else "")
            st.markdown(
                f"**{_cand['description']}** · "
                f"{fmt_dual(_cand['amount_eur'], DC, rates)} · "
                f"{_cand['category']}{_sub} · {_cand.get('date') or 'today'}")
            _src = _cand.get("source_email")
            st.caption(f"confidence {_cand.get('confidence', 0):.0%}"
                       + (f" · from {_src}" if _src else ""))
            _a1, _a2 = st.columns(2)
            if _a1.button("Accept & book", key=f"mail_acc_{_mi}",
                          type="primary", icon=":material/check:",
                          width="stretch"):
                from services import commands as _cmds

                try:
                    _res = _cmds.add_expense(
                        user_id, description=_cand["description"],
                        amount_eur=float(_cand["amount_eur"]),
                        category=_cand.get("category"),
                        subcategory=_cand.get("subcategory") or "",
                        date=_cand.get("date"), via="email")
                except Exception as _exc:
                    st.error(f"Couldn't book: {_exc}",
                             icon=":material/block:")
                else:
                    q.bump_db_version()
                    st.session_state["exp_flash"] = (
                        "success",
                        f"Booked {_cand['description']} — " + _res.undo_token.description
                        if getattr(_res, "undo_token", None)
                        else f"Booked {_cand['description']}.")
                _rest = [c for j, c in enumerate(_mail_cands) if j != _mi]
                st.session_state["mail_candidates"] = _rest
                st.session_state["mail_parsed_once"] = True
                st.rerun()
            if _a2.button("Discard", key=f"mail_dis_{_mi}",
                          icon=":material/close:", width="stretch"):
                st.session_state["mail_candidates"] = [
                    c for j, c in enumerate(_mail_cands) if j != _mi]
                st.session_state["mail_parsed_once"] = True
                st.rerun()

# ── Receipt scan (OCR on the server; phone just sends the photo) ─────────────

def _receipt_candidate_value(receipt_result, field):
    candidate = getattr(receipt_result, field, None) if receipt_result else None
    return candidate.value if candidate else None


def _receipt_candidate_label(candidate) -> str:
    value = getattr(candidate, "value", "")
    confidence = float(getattr(candidate, "confidence", 0.0) or 0.0)
    return f"{value} ({confidence:.0%})"


def _render_receipt_uncertainty(receipt_result) -> None:
    if not receipt_result:
        return
    for field in ("merchant", "total", "date", "currency"):
        candidate = getattr(receipt_result, field, None)
        alternatives = list((receipt_result.alternatives or {}).get(field, []))
        if candidate and candidate.confidence >= LOW_CONF and not alternatives:
            continue
        label = field.replace("_", " ")
        if alternatives:
            options = [candidate, *alternatives] if candidate else alternatives
            rendered = " · ".join(_receipt_candidate_label(option) for option in options)
            st.warning(f"We found multiple possible {label}s: {rendered}")
        elif candidate:
            st.warning(f"The {label} is low confidence ({candidate.confidence:.0%}); please verify it.")
        else:
            st.warning(f"We could not confidently read the {label}; please enter it manually.")


def _configured_ocr_runner(settings):
    config = get_local_ocr_config(settings)
    if config["engine"] == "ovisocr2":
        from ingestion.receipt.ovisocr2_engine import OCR_ENGINE_VERSION, run_ovisocr2

        def runner(image, stage="pass1"):
            return run_ovisocr2(image, stage=stage, endpoint=config["endpoint"],
                                model=config["model"])

        version = f"{OCR_ENGINE_VERSION}:{config['model']}:{config['endpoint']}"
        return runner, version
    from ingestion.receipt.rapidocr_engine import OCR_ENGINE_VERSION, run_rapidocr
    return run_rapidocr, OCR_ENGINE_VERSION


def _receipt_ocr_runtime(result):
    document = result.get("document") if isinstance(result, dict) else None
    if document is None and isinstance(result, dict):
        receipt_result = result.get("receipt_result")
        document = getattr(receipt_result, "document", None)
    return (str(getattr(document, "engine", "unknown") or "unknown"),
            str(getattr(document, "model_version", "unknown") or "unknown"))


with st.expander("Scan a receipt — local OCR", expanded=True,
                 icon=":material/photo_camera:"):
    st.caption(":material/shield: Local privacy: the receipt image stays on this PC. "
               "OvisOCR2, if selected, is a local runtime you provide; no model is "
               "downloaded or bundled by the app.")
    cam_img = st.camera_input("Take a photo of the receipt", key="receipt_cam")
    up_img  = st.file_uploader("Or upload a photo", type=["png","jpg","jpeg"],
                               key="receipt_up")
    image_bytes = None
    if cam_img is not None:
        image_bytes = cam_img.getvalue()
    elif up_img is not None:
        image_bytes = up_img.getvalue()

    if image_bytes is not None:
        image_key = hashlib.sha256(image_bytes).hexdigest()
        if st.session_state.get("receipt_review_image_key") != image_key:
            # E6: scan-time fallback currency — read the user's setting once.
            try:
                _settings = q.get_settings(user_id) or {}
            except Exception:
                _settings = {}
            DC = (str(_settings.get("default_currency") or "").strip().upper()
                  or "EUR")
            _ocr_runner, _ocr_version = _configured_ocr_runner(_settings)
            result = analyze_receipt(image_bytes, q.expenses(user_id),
                                     user_id=user_id, default_currency=DC,
                                     ocr_runner=_ocr_runner,
                                     ocr_engine_version=_ocr_version)
            st.session_state["receipt_review_image_key"] = image_key
            st.session_state["receipt_review_result"] = result
            receipt_result = result.get("receipt_result")
            extracted_date = _receipt_candidate_value(receipt_result, "date")
            extracted_currency = _receipt_candidate_value(receipt_result, "currency")
            extracted_amount = _receipt_candidate_value(receipt_result, "total")
            st.session_state["rcpt_date"] = extracted_date if isinstance(extracted_date, date) else date.today()
            st.session_state["rcpt_amt"] = float(
                extracted_amount if extracted_amount is not None else result.get("amount") or 0.0
            )
            st.session_state["rcpt_desc"] = result.get("merchant") or ""
            st.session_state["rcpt_cat"] = result.get("category") if result.get("category") in CAT_LIST else CAT_LIST[0]
            st.session_state["rcpt_sub"] = result.get("subcategory") or "—"
            st.session_state["rcpt_cur"] = (
                extracted_currency if extracted_currency in SUPPORTED_CURRENCIES else DC
            )
            st.session_state["rcpt_notes"] = ""
        else:
            result = st.session_state.get("receipt_review_result") or {}
        _ocr_engine, _ocr_model = _receipt_ocr_runtime(result)
        st.caption(f"OCR used: {_ocr_engine} · model {_ocr_model}")
        if not result["ok"]:
            if result.get("reason") == "ocr_not_installed":
                st.warning("Tesseract isn't installed on the server PC yet. "
                           "Install it once with "
                           "`winget install UB-Mannheim.TesseractOCR` — the app "
                           "detects it automatically (no PATH setup or restart needed).")
            else:
                st.warning("OCR couldn't read that image — try a sharper, "
                           "straighter photo, or enter the expense manually below.")
            # OCR-02: cloud fallback is explicit OPT-IN — images are never
            # uploaded unless the user enabled it in Settings.
            try:
                _cloud_ok = bool(q.get_settings(user_id).get("ocr_cloud_fallback"))
            except Exception:
                _cloud_ok = False
            if _cloud_ok:
                st.caption(":material/info: Cloud OCR fallback is enabled, but no "
                           "vision provider is configured yet — nothing was uploaded.")
            else:
                st.caption(":material/shield: Images never leave this PC. A cloud "
                           "vision fallback exists but is OFF (enable it in "
                           "Settings → Notifications → AI assistant if you ever want it).")
        else:
            st.success("Text recognised — check the details, then save (or fix anything wrong).")
            receipt_result = result.get("receipt_result")
            _render_receipt_uncertainty(receipt_result)
            # E6: quietly flag a currency that was assumed, not read.
            try:
                _cur_cand = getattr(receipt_result, "currency", None) if receipt_result else None
                _cur_reasons = list(getattr(_cur_cand, "reasons", None) or [])
                if _cur_cand is not None and (
                    float(getattr(_cur_cand, "confidence", 0.0) or 0.0) < LOW_CONF
                    or any("fallback" in str(r).lower() for r in _cur_reasons)
                ):
                    st.caption(f"Assumed {DC} — not found on receipt")
            except Exception:
                pass
            with st.expander("Raw OCR text", expanded=False):
                st.code((result["text"] or "")[:500], language=None)

            # Category/currency feed BOTH the item-review import and the
            # single-expense fallback below — define them BEFORE any consumer.
            # Streamlit reruns top-to-bottom per interaction; defining them
            # here fixes NameError: r_cur when item rows rendered first.
            r_cat = st.selectbox(
                "Category", CAT_LIST,
                index=CAT_LIST.index(result["category"])
                if result["category"] in CAT_LIST else 0,
                key="rcpt_cat")
            r_cur = st.selectbox(
                "Currency", list(SUPPORTED_CURRENCIES.keys()),
                index=(list(SUPPORTED_CURRENCIES.keys()).index(st.session_state.get("rcpt_cur", DC))
                       if st.session_state.get("rcpt_cur", DC) in SUPPORTED_CURRENCIES else 0),
                key="rcpt_cur")

            # ── OCR-02: row-level item review ────────────────────────────
            from ingestion.receipt.line_item_extractor import (
                EUR_TOLERANCE, extract_line_items, reconcile)
            from services.commands import ReceiptItemsError, save_receipt_items

            stated_total = float(result.get("amount") or 0.0)
            items = extract_line_items(result.get("text"))
            if items:
                doc_conf = getattr(getattr(receipt_result, "document", None),
                                   "mean_confidence", 0.0) or 0.0
                if 0 < doc_conf < LOW_CONF:
                    st.warning(
                        f"Scan confidence is low ({doc_conf:.0%}) — check "
                        "every row before importing.")
                rec = reconcile(items, stated_total)
                if not rec["ok"]:
                    st.warning(
                        f"The item rows sum to {rec['items_total']:.2f} but the "
                        f"receipt says {stated_total:.2f} "
                        f"(difference {rec['delta']:+.2f}). Accept, edit or "
                        "reject each row below — nothing imports silently.")
                kept: list[dict] = []
                for idx, it in enumerate(items):
                    c_desc, c_qty, c_unit, c_tot, c_keep = st.columns(
                        [3, 0.7, 1.1, 1.1, 0.9])
                    keep = c_keep.checkbox("Keep", value=True,
                                           key=f"rcpt_item_keep_{idx}")
                    desc = c_desc.text_input("Item", value=it["description"],
                                             key=f"rcpt_item_desc_{idx}",
                                             label_visibility="collapsed")
                    qty = c_qty.number_input("Qty",
                                             value=int(it.get("quantity") or 1),
                                             min_value=1, max_value=999, step=1,
                                             key=f"rcpt_item_qty_{idx}",
                                             label_visibility="collapsed")
                    unit = c_unit.number_input("Unit price",
                                               value=float(it.get("unit_price") or 0.0),
                                               min_value=0.0, step=0.01,
                                               key=f"rcpt_item_unit_{idx}",
                                               label_visibility="collapsed")
                    tot = c_tot.number_input("Line total",
                                             value=float(it.get("line_total") or 0.0),
                                             min_value=-MAX_AMOUNT, max_value=MAX_AMOUNT,
                                             step=0.01,
                                             key=f"rcpt_item_total_{idx}",
                                             label_visibility="collapsed")
                    if keep and desc.strip() and float(tot) > 0:
                        kept.append({"description": desc.strip(),
                                     "quantity": int(qty),
                                     "unit_price": float(unit),
                                     "line_total": float(tot),
                                     "amount_eur": to_eur(float(tot), r_cur, rates)})
                kept_total = round(sum(k["line_total"] for k in kept), 2)
                live_mismatch = abs(kept_total - stated_total) > EUR_TOLERANCE
                st.caption(f"{len(kept)} of {len(items)} rows kept · "
                           f"items total {fmt_dual(kept_total, DC, to_eur(kept_total, DC, rates))}"
                           + ("" if not live_mismatch else
                              f" · receipt total {fmt_dual(stated_total, DC, to_eur(stated_total, DC, rates))}"))
                confirm_mismatch = False
                if live_mismatch:
                    confirm_mismatch = st.checkbox(
                        "Import anyway — I checked the rows against the paper receipt",
                        key="rcpt_mismatch_confirm")
                if st.button(
                    f"Save {len(kept)} items as expenses",
                    type="primary", icon=":material/save:",
                    disabled=(live_mismatch and not confirm_mismatch),
                    key="rcpt_save_items"):
                    try:
                        save_receipt_items(
                            user_id, kept, entry_date=date.today(),
                            currency=r_cur, category=r_cat,
                            subcategory=(result.get("subcategory") or ""),
                            notes=(result.get("merchant") or "").strip(),
                            source_total_eur=stated_total,
                            merchant=result.get("merchant"),
                        )
                    except ReceiptItemsError as e:
                        st.error(f"Couldn't save: {e}")
                    except Exception as e:
                        st.error(f"Couldn't save: {e}")
                    else:
                        q.bump_db_version()
                        st.success(f"Saved {len(kept)} items from this receipt.",
                                   icon=":material/check:")
                        st.rerun()

            # ── Single-expense fallback (no nested form — AppTest-safe) ──
            # r_cat/r_cur are defined above (shared with the item review).
            r1, r2 = st.columns(2)
            with r1:
                r_date = st.date_input("Date", value=date.today(), key="rcpt_date")
                r_sub  = st.selectbox(
                    "Subcategory", ["—"] + CATEGORIES[r_cat],
                    index=(list(["—"] + CATEGORIES[r_cat]).index(result["subcategory"])
                           if result["subcategory"] in CATEGORIES[r_cat] else 0),
                    key="rcpt_sub")
            with r2:
                _ocr_amt = float(result["amount"]) if pd.notna(result["amount"]) else 0.0
                r_amt  = st.number_input(f"Amount ({get_currency_symbol(r_cur)})", value=_ocr_amt,
                                         min_value=0.0, max_value=MAX_AMOUNT,
                                         step=0.50, format="%.2f", key="rcpt_amt")
                r_desc = st.text_input("Description", value=result["merchant"] or "",
                                       key="rcpt_desc")
            r_notes = st.text_input("Notes (optional)", key="rcpt_notes")
            if result["confidence"] and result["confidence"] > 0:
                st.caption(f"Category suggested by your trained classifier "
                           f"(confidence {result['confidence']:.0%}).")
            c_save, c_rej = st.columns(2)
            with c_save:
                r_save = st.button("Save expense", type="primary", width="stretch",
                                   icon=":material/save:", key="rcpt_save_btn")
            with c_rej:
                r_rej = st.button("Reject", width="stretch", icon=":material/delete:",
                                  key="rcpt_reject_btn")

            if r_save:
                if not (r_desc.strip() and float(r_amt) > 0):
                    safe_error("Please add a description and an amount before saving.")
                else:
                    _fresh_rcpt = q.expenses(user_id)
                    dup_rcpt = False
                    if not _fresh_rcpt.empty:
                        dup_rcpt = (
                            (_fresh_rcpt["date"].dt.date == r_date)
                            & (_fresh_rcpt["description"] == r_desc.strip())
                            & (_fresh_rcpt["amount_eur"].round(2) == round(to_eur(float(r_amt), DC, rates), 2))
                        ).any()
                    if dup_rcpt:
                        st.toast("Already saved — duplicate prevented.", icon=":material/check:")
                        st.rerun()
                    ae = to_eur(float(r_amt), r_cur, rates)
                    suggested_cat = result.get("category")
                    conf = float(result.get("confidence") or 0.0)
                    final_sub = r_sub if r_sub != "—" else ""
                    suggested_sub = result.get("subcategory") or ""
                    try:
                        add_expense(user_id, {
                        "date": r_date,
                        "category": r_cat,
                        "subcategory": final_sub,
                        "description": r_desc.strip(),
                        "amount": float(r_amt), "currency": r_cur, "amount_eur": ae,
                        "recurring": False, "notes": (r_notes or "") + " (scanned receipt)",
                        # ML telemetry: what was suggested and whether it stuck
                        "suggest_source": result.get("source"),
                        "suggest_category": suggested_cat,
                        "suggest_confidence": conf or None,
                        "suggest_model_version": result.get("model_version"),
                        "suggest_merchant": (result.get("merchant") or "").strip().lower(),
                        "suggest_accepted": (r_cat == suggested_cat) if suggested_cat else None,
                        "suggest_subcategory": suggested_sub or None,
                        "suggest_subcategory_confidence": result.get("subcategory_confidence"),
                        "suggest_subcategory_source": result.get("subcategory_source"),
                        "suggest_subcategory_accepted": (final_sub == suggested_sub) if suggested_sub else None,
                        })
                    except Exception as e:
                        st.error(f"Couldn't save: {e}")
                    else:
                        q.bump_db_version()
                        st.success(f"**{r_desc}** — {fmt_dual(float(r_amt), DC, ae)}",
                                   icon=":material/check:")
                        st.balloons()
                        st.rerun()
            if r_rej:
                st.toast("Receipt discarded — nothing was saved.", icon=":material/delete:")
                st.rerun()

# #23: category suggestion for manual entry — runs on the typed description
# even while the form below is unsubmitted (widget states sync on any rerun).
sug_col, _sp = st.columns([1, 3])
with sug_col:
    if st.button(":material/auto_awesome: Suggest category", key="exp_suggest_btn",
                 help="Guesses category/subcategory from the description "
                      "using your own labelled history (ML when active, "
                      "keyword rules otherwise)."):
        _d = str(st.session_state.get("exp_desc") or "")
        if not _d.strip():
            st.toast("Type a description first — the guess runs on it.",
                     icon=":material/edit:")
        else:
            _pick = pick_manual_suggestion(q.expenses(user_id), _d, user_id=user_id)
            if not _pick:
                st.toast("No guess yet — more labelled expenses will help.",
                         icon=":material/psychology:")
            else:
                st.session_state["exp_suggestion"] = _pick
                st.session_state["exp_cat_outer"] = _pick["cat"]
                if _pick["sub"]:
                    st.session_state["exp_sub_inner"] = _pick["sub"]

oc1, oc2 = st.columns([3, 1])
with oc1:
    cat = st.selectbox("Category", CAT_LIST, key="exp_cat_outer")
with oc2:
    cur = st.selectbox("Currency", list(SUPPORTED_CURRENCIES.keys()), key="exp_cur_outer")
sym = get_currency_symbol(cur)
if (_sg := st.session_state.get("exp_suggestion")):
    st.caption(f"✨ {_sg['source']} suggestion: **{_sg['cat']}**"
               + (f" › {_sg['sub']}" if _sg.get("sub") else "")
               + (f" · {_sg['conf'] * 100:.0f}% confidence" if _sg.get("conf") else "")
               + " — override freely; keeping it teaches the model.")

with st.form("exp_form", clear_on_submit=True):
    f1, f2 = st.columns(2)
    with f1:
        exp_date = st.date_input("Date", value=date.today())
        subcat   = st.selectbox("Subcategory", ["—"] + CATEGORIES[cat],
                                key="exp_sub_inner")
    with f2:
        amount  = st.number_input(f"Amount ({sym})", min_value=0.0,
                                  max_value=MAX_AMOUNT, step=0.50, format="%.2f",
                                  value=0.0)
        is_rec  = st.checkbox("Also save as recurring template")
    desc  = st.text_input("Description *", placeholder="e.g. Lidl weekly shop",
                          key="exp_desc")
    notes = st.text_input("Notes (optional)")
    saved = st.form_submit_button("Save expense", width="stretch", type="primary",
                                  icon=":material/save:")

if saved:
    if not desc.strip():
        safe_error("Please add a description so you can find this expense later.")
    elif amount <= 0:
        safe_error("Amount must be greater than 0.")
    else:
        rec_id = None
        try:
            _fresh_dup = q.expenses(user_id)
            # T4-002: normalized dedup (reuse bank_import:316 pattern)
            _norm = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()
            if not _fresh_dup.empty and (
                (_fresh_dup["date"].dt.date == exp_date)
                & (_fresh_dup["description"].apply(_norm) == _norm(desc))
                & (_fresh_dup["amount_eur"].round(2) == round(to_eur(amount, cur, rates), 2))
            ).any():
                st.toast("Already saved — duplicate prevented.", icon=":material/check:")
                st.rerun()
            ae = to_eur(amount, cur, rates)
            if is_rec:
                rec_id = add_recurring(user_id, {
                    "category": cat,
                    "subcategory": subcat if subcat != "—" else "",
                    "description": desc, "amount": amount,
                    "currency": cur, "amount_eur": ae,
                    "notes": notes, "active": True,
                })
            # #23: suggestion telemetry — whether the user kept or overrode
            # the suggested category feeds the model's feedback loop.
            _sug = st.session_state.pop("exp_suggestion", None) or {}
            _exp_row = {
                "date": exp_date, "category": cat,
                "subcategory": subcat if subcat != "—" else "",
                "description": desc, "amount": amount,
                "currency": cur, "amount_eur": ae,
                "recurring": is_rec, "rec_template_id": rec_id,
                "notes": notes,
            }
            if _sug:
                _exp_row.update({
                    "suggest_source": _sug.get("source"),
                    "suggest_category": _sug.get("cat"),
                    "suggest_confidence": (_sug.get("conf") or None),
                    "suggest_accepted": (_sug.get("cat") == cat),
                })
            add_expense(user_id, _exp_row)
        except Exception as e:
            # If the recurring template was created but the expense save failed,
            # recycle the orphan template (mark it inactive) so it is not left active.
            if rec_id:
                try:
                    update_recurring(user_id, rec_id, {"active": False})
                except Exception:
                    pass
                try:
                    q.bump_db_version()
                except Exception:
                    pass
            st.error(f"Couldn't save: {e}")
        else:
            q.bump_db_version()
            # #13: flash + rerun so the history table reflects the new row.
            st.session_state["exp_flash"] = (
                "success", f"**{desc}** — {fmt_dual(amount, cur, ae)}")
            st.balloons()
            st.rerun()

def _valid_amount(value) -> bool:
    """Reject non-finite / out-of-range amounts for the batch editor.

    Thin alias for the canonical domain guard (see domain.validation
    .is_valid_amount): accepts only finite floats > 0 and <= MAX_AMOUNT so
    bad data-editor rows are surfaced with per-row messaging before they ever
    reach SQLite. Kept as an import alias rather than a local copy so tests
    can exercise the logic without executing this page in bare mode.
    """
    return is_valid_amount(value)


# ── Expense history ───────────────────────────────────────────────────────────
st.subheader("Expense history")
df_exp = q.expenses(user_id)

if not df_exp.empty:
    def _reset_hist_page():
        """Jump back to the first page whenever filters or page size change."""
        st.session_state["exp_hist_page"] = 0

    sc1, sc2, sc3 = st.columns([3, 2, 2])
    with sc1: srch = st.text_input("Search", placeholder="Search description...", key="exp_srch",
                                   on_change=_reset_hist_page)
    with sc2: catf = st.multiselect("Category filter", CAT_LIST, key="exp_catf",
                                    on_change=_reset_hist_page)
    with sc3: curf = st.multiselect("Currency filter", list(SUPPORTED_CURRENCIES.keys()), key="exp_curf",
                                    on_change=_reset_hist_page)

    psz1, psz2 = st.columns([1, 3])
    with psz1:
        page_size = st.selectbox("Rows per page", [25, 50, 100], index=1,
                                 key="exp_hist_size", on_change=_reset_hist_page)

    v = df_exp.sort_values("date", ascending=False).copy()
    if srch: v = v[v["description"].str.contains(srch, case=False, na=False)]
    if catf: v = v[v["category"].isin(catf)]
    if curf: v = v[v["currency"].isin(curf)]

    # ── Pagination: page state, clamping, nav controls ───────────────────────
    total = len(v)
    page = st.session_state.get("exp_hist_page", 0)
    max_page = (total - 1) // page_size if total else 0
    if page > max_page:                      # clamp if the list shrank (e.g. after a delete)
        page = max_page
    st.session_state["exp_hist_page"] = page

    start = page * page_size
    end = min(start + page_size, total)

    nv1, nv2, nv3 = st.columns([1, 2, 1], vertical_alignment="center")
    with nv1:
        prev_clicked = st.button(":material/chevron_left: Newer",
                                 key="exp_hist_prev", disabled=(page <= 0),
                                 width="stretch")
    with nv2:
        if total:
            st.caption(f"Showing {start + 1}–{end} of {total} — "
                       "edit cells below, tick Trash to trash.")
        else:
            st.caption("Showing 0 of 0 — no matching rows.")
    with nv3:
        next_clicked = st.button("Older :material/chevron_right:",
                                 key="exp_hist_next", disabled=(page >= max_page),
                                 width="stretch")

    if prev_clicked:
        st.session_state["exp_hist_page"] = max(0, page - 1)
        st.rerun()
    if next_clicked:
        st.session_state["exp_hist_page"] = min(max_page, page + 1)
        st.rerun()

    # ── Inline editor (edit or trash directly in the table) ──────────────────
    edit_df = v.iloc[start:end].copy()
    edit_df["trash"] = False

    def _same(a, b):
        if pd.isna(a) and pd.isna(b):
            return True
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return float(a) == float(b)
        try:
            return pd.Timestamp(a) == pd.Timestamp(b)
        except Exception:
            return str(a) == str(b)

    edited = st.data_editor(
        edit_df[["id","date","category","subcategory","description","amount","currency","notes","trash"]],
        key=f"exp_editor_{page}",
        num_rows="fixed",
        hide_index=True,
        column_config={
            "id": None,
            "date": st.column_config.DateColumn("Date"),
            "category": st.column_config.SelectboxColumn("Category", options=CAT_LIST),
            # T4-001: keep broad options for display but whitelist is enforced on save (per CATEGORIES[cat])
            "subcategory": st.column_config.SelectboxColumn("Subcategory", options=["—"] + ALL_SUBCATS),
            "description": st.column_config.TextColumn("Description"),
            "amount": st.column_config.NumberColumn("Amount", format="%.2f",
                                                  min_value=0.0, max_value=MAX_AMOUNT),
            "currency": st.column_config.SelectboxColumn("Currency",
                                                         options=list(SUPPORTED_CURRENCIES.keys())),
            "notes": st.column_config.TextColumn("Notes"),
            "trash": st.column_config.CheckboxColumn("Trash", default=False),
        },
    )

    c_save, c_trash = st.columns(2)
    with c_save:
        save_changes = st.button("Save changes", type="primary", width="stretch",
                                 icon=":material/save:")
    with c_trash:
        trash_selected = st.button("Move ticked rows to trash", type="secondary",
                                   width="stretch", icon=":material/delete:")

    if save_changes:
        # Collect valid per-row diffs; apply atomically via Unit-of-Work.
        pending: list[dict] = []
        rejected = 0
        for _, row in edited.iterrows():
            rid  = str(row["id"])
            orig = df_exp[df_exp["id"] == rid]
            if orig.empty:
                continue
            orig = orig.iloc[0]
            coerced = dict(row)
            for _c in ("subcategory", "notes", "category", "currency"):
                v = coerced.get(_c)
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    coerced[_c] = ""
                else:
                    sv = str(v).strip()
                    coerced[_c] = "" if sv.lower() == "nan" else sv
            dv = coerced.get("description")
            if dv is None or (isinstance(dv, float) and pd.isna(dv)):
                coerced["description"] = ""
            else:
                sv = str(dv)
                coerced["description"] = "" if sv.strip().lower() == "nan" else sv
            if coerced.get("subcategory") == "—":
                coerced["subcategory"] = ""
            upd = {}
            for col in ["date","category","subcategory","description","amount","currency","notes"]:
                if not _same(coerced[col], orig[col]):
                    upd[col] = coerced[col]
            if not upd:
                continue
            _final_cat = str(upd.get("category", orig["category"]))
            _final_sub = str(upd.get("subcategory", orig.get("subcategory", "") or ""))
            if _final_sub and _final_sub != "—" and _final_sub not in CATEGORIES.get(_final_cat, []):
                upd["subcategory"] = ""
            elif upd.get("subcategory") == "—":
                upd["subcategory"] = ""
            if "amount" in upd and not _valid_amount(coerced["amount"]):
                rejected += 1
                continue
            if "description" in upd and not str(coerced["description"]).strip():
                rejected += 1
                continue
            if "amount" in upd or "currency" in upd:
                amt = float(upd.get("amount", orig["amount"]))
                cur2 = str(upd.get("currency", orig["currency"]))
                if not cur2 or cur2.lower() == "nan":
                    cur2 = "EUR"
                    upd["currency"] = cur2
                upd["amount_eur"] = to_eur(amt, cur2, rates)
            pending.append({"id": rid, "fields": upd})
        if not pending and rejected:
            safe_error(f"{rejected} row(s) not saved — amount/description must not be empty.")
        elif not pending:
            st.caption("No changes detected.")
        else:
            try:
                from services.commands import bulk_update_expenses as _bulk_upd
                res = _bulk_upd(user_id, pending)
            except Exception as e:
                st.error(f"Couldn't save: {e}")
            else:
                if res.changed and res.revision is not None:
                    try:
                        st.session_state.db_version = int(res.revision)
                        st.session_state["_snap_version"] = int(res.revision)
                    except Exception:
                        pass
                    if rejected:
                        st.toast(f"{len(res.affected_ids)} updated, {rejected} rejected.", icon=":material/check:")
                    else:
                        st.toast(f"{len(res.affected_ids)} row(s) updated", icon=":material/check:")
                    st.rerun()
                else:
                    st.caption("No changes saved.")

    if trash_selected:
        ids = [str(row["id"]) for _, row in edited.iterrows() if bool(row.get("trash"))]
        if not ids:
            st.caption("Tick the Trash checkbox on the rows you want to trash.")
        else:
            try:
                from services.commands import bulk_soft_delete_expenses as _bulk_del
                res = _bulk_del(user_id, ids)
            except Exception as e:
                st.error(f"Couldn't save: {e}")
            else:
                if res.changed and res.revision is not None:
                    try:
                        st.session_state.db_version = int(res.revision)
                        st.session_state["_snap_version"] = int(res.revision)
                    except Exception:
                        pass
                    st.toast(f"{len(res.affected_ids)} row(s) moved to trash — you can restore them below.", icon=":material/delete:")
                    st.rerun()
                else:
                    st.caption("Nothing trashed.")

    # Restore deleted
    df_deleted = q.expenses(user_id, include_deleted=True)
    df_deleted = df_deleted[df_deleted["is_deleted"] == True]
    if not df_deleted.empty:
        with st.expander(f"Recently deleted ({len(df_deleted)})", icon=":material/delete:"):
            for _, row in df_deleted.iterrows():
                rc1, rc2, rc3 = st.columns([3, 2, 1])
                with rc1: st.write(f"{row['description']} — {row['category']}")
                with rc2: st.write(fmt_row(row["amount_eur"], row["amount"], row["currency"], DC, rates))
                with rc3:
                    if st.button("Restore", key=f"rst_{row['id']}", width="stretch",
                                 icon=":material/undo:"):
                        try:
                            restore_expense(user_id, row["id"])
                        except Exception as e:
                            st.error(f"Couldn't save: {e}")
                        else:
                            q.bump_db_version()
                            st.toast("Expense restored!", icon=":material/undo:")
                            st.rerun()

    with st.expander("Export", icon=":material/download:"):
        st.download_button("Download expenses.xlsx", data=to_excel(df_exp),
                           file_name="expenses.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:")
else:
    st.caption("No expenses yet — add your first one above.")
