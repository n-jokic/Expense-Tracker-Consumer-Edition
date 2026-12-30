# OCR & Categorization — Receipt Scanning and Learned Category Suggestion

> **Note (2026-12-28):** the Streamlit app was removed (NJO-19, ADR-035). Passages below about `app.py`, `app_pages/`, `queries.py`,
> `insights.py`, `st.*` or a rerun are history. `bank_import.py` is now `services/bank_import_commands.py`. The calculations, the rules and the "Desktop app" notes are current.

> **Owner:** Agent 6 — Ingestion Pipeline
> **Sources of truth:** `ingestion/receipt/service.py` (receipt pipeline), `ocr.py` (136, compatibility layer and Tesseract helpers), `forecasting.py` 585-1000 (categorizer), `ml/registry.py` (model versions), `bank_import.py` `KEYWORD_MAP` + `categorize_expense`, `pdf_import.py` `_parse_amount_core`

## 1. Purpose & Scope

How a receipt photo becomes a single described expense (amount, merchant, category/subcategory) before the user ever confirms it. Two subsystems:

* **OCR** — RapidOCR first, Tesseract as the fallback, field extraction with confidence, amount/merchant heuristics.
* **Categorization** — keyword-map fallback, learned TF-IDF + LogisticRegression classifier + per-category subcategorizers, confidence-gated fallback chain, dataset-fingerprint cache, and invalidation.

Bank CSV/PDF ingestion is in `import-pipeline.md`.

**Desktop app:** `POST /api/web/v1/activity/receipts/analyze` reads an image and saves nothing; `POST /api/web/v1/activity/receipts/items` saves the reviewed rows through `services/receipt_commands.py` (`server/desktop/activity_receipts.py`). `GET /api/web/v1/activity/categorization/suggest` gives one category suggestion. Model versions are managed in Settings through `/api/web/v1/ml/models` (`server/desktop/ml.py`). The legacy page is `app_pages/log_expense.py`.

## 2. System Diagram

```
image bytes ──► ingestion.receipt.service.analyze_receipt   (ocr.analyze_receipt delegates to it)
                 ├─► result cache: 128 images, 15 minutes, key = image hash + engine version
                 ├─► preprocess_image (limits: 20 MB, 16 MP, 4000 px; bad image -> reason "invalid_image")
                 ├─► RapidOCR pass 1 (local models)
                 │     mean confidence < 0.75 or total confidence < 0.80 -> pass 2 with more contrast,
                 │     the better of the two results wins
                 ├─► RapidOCR not available -> ocr.ocr_image (Tesseract, 30 s timeout), fallback_code is set
                 ├─► extractors: total, merchant, date, currency; each with confidence and alternatives
                 └─► forecasting.suggest_category_and_subcategory(merchant)
                      ├─► active model version (ml.registry), trained model cached by user+version+fingerprint
                      └─► categorize_expense (KEYWORD_MAP fallback)
                ──► {ok, text, amount, merchant, category, subcategory, confidence, source,
                     model_version, subcategory_confidence, subcategory_source, reason,
                     fallback_code, elapsed_ms, receipt_result, document}
                ──► UI prefill (user accepts / edits / rejects; never auto-saved)
```

OCR runs **on the PC**, in the browser app and in the desktop app. The phone app has no receipt upload. A missing OCR engine never crashes the app. `extract_line_items` and `reconcile` (`ingestion/receipt/line_item_extractor.py`) split a receipt into item rows and compare their sum with the total.

## 3. Tesseract Binary Resolution — `_find_tesseract`

`winget install UB-Mannheim.TesseractOCR` writes the Registry but does **not** add `PATH`, so a plain `shutil.which` lookup keeps failing after install. Resolution order:

1. **PATH** — `shutil.which("tesseract")` → return immediately if found.
2. **Well-known paths** (checked in order):
   * `C:\Program Files\Tesseract-OCR\tesseract.exe`
   * `C:\Program Files (x86)\Tesseract-OCR\tesseract.exe`
   * `%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe`
   * `%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe`
3. **Windows Registry** — `winreg` over both hives × both key paths × both value names:
   * Hives: `HKEY_LOCAL_MACHINE`, `HKEY_CURRENT_USER`
   * Key paths: `SOFTWARE\Tesseract-OCR`, `SOFTWARE\WOW6432Node\Tesseract-OCR` (32-bit install on 64-bit OS)
   * Value names: `InstallDir`, `Path` (alternative name some installers use)
   * Each `InstallDir` → `os.path.join(install_dir, "tesseract.exe")` appended to candidates.
   * Registry access wrapped in `try/except OSError` per key/value; whole block in outer `try/except Exception` so non-Windows (no `winreg`) never raises.
4. **Filesystem probe** — first `candidate` where `os.path.isfile(c)` → return that path; else `None`.

Result is assigned to `pytesseract.pytesseract.tesseract_cmd` before `image_to_string`.

## 4. Tesseract Execution — `ocr_image` (30 s process timeout)

```python
_OCR_TIMEOUT_S = 30

def ocr_image(image_bytes: bytes) -> tuple[str|None, str|None]:
    # (text, reason) — reason is None on success
```

1. `import pytesseract`; call `_find_tesseract()` → if `None`: return `(None, "ocr_not_installed")`.
2. Set `pytesseract.pytesseract.tesseract_cmd`.
3. `preprocess_image(image_bytes, stage="pass2")` applies the same limits as RapidOCR; a `ValueError` → `(None, "invalid_image")`.
4. `pytesseract.image_to_string(img, timeout=_OCR_TIMEOUT_S)`: the timeout stops the Tesseract process, so no worker thread is needed.
5. Any other exception, also the timeout → `(None, "ocr_failed")`.

Never raises to the caller — UI maps `(None, reason)` to a hint.

Reason strings surfaced: `"ocr_not_installed"` (binary not found), `"ocr_failed"` (exception or 30 s timeout), `"invalid_image"` (not an image, or over a limit), `None` on success.

## 5. Amount Extraction

The main pipeline takes the total from `ingestion/receipt/total_extractor.py` (`extract_total_candidates`), which ranks candidates by the words near them. The helpers below live in `ocr.py`; the pipeline uses `guess_total_amount` and `guess_merchant` only when the extractors find nothing.

### 5.1 Regex & core parser

* `_AMOUNT_RE` (in `ocr.py`) — matches only amounts with a decimal part (bare integers like quantities/times do **not** match):
  ```python
  _AMOUNT_RE = re.compile(
    r"(?<![\d.,])(?:"
    r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?"  # 1.234 or 1.234,56
    r"|\d{1,3}(?:[.,]\d{3})*[.,]\d{2}"     # 12,50 or 1.234,56
    r"|\d+[.,]\d{2}"                       # 1234,56
    r")(?![\d.,])"
  )
  ```
* `_DATE_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b")` — stripped **before** amount scanning so `15.05.2024` never becomes an amount.
* `_TOTAL_KEYS = ("total","ukupno","suma","svega","amount due","to pay","grand total","плати","укупно")` — Serbian/Macedonian terms included.
* Shared numeric conversion via `pdf_import._parse_amount_core`: both separators → last is decimal; single-dot/commas with all trailing groups len 3 → thousands; otherwise decimal. Filtered to `0.01 <= val <= 1_000_000`.

### 5.2 `extract_amounts(text) -> list[float]`

1. `cleaned = _DATE_RE.sub(" ", text)`.
2. For each `_AMOUNT_RE.finditer(cleaned)`, `_parse_amount_core(m.group())` → keep if in range.

Tests: `1.234,56` → 1234.56 (EU), `1,234.56` → 1234.56 (US), `1.234` → 1234 (Serbian thousands), `1234,56` → 1234.56 (comma decimal), dates ignored.

### 5.3 `guess_total_amount(text) -> float|None`

Best guess for the receipt total:

1. `amounts = extract_amounts(text)`; if empty → `None`.
2. Scan lines top-to-bottom: first line where `any(k in line.lower() for k in _TOTAL_KEYS)` and `extract_amounts(line)` non-empty → `return max(line_amounts)` (handles lines like `UKUPNO 1.200 din`).
3. Else fallback → `max(amounts)` (largest plausible amount — usually the total).

### 5.4 `guess_merchant(text) -> str|None`

First line that survives:

* `3 <= len(s) <= 60`, non-empty, not pure amounts (`extract_amounts(s)` empty), not containing any `_TOTAL_KEYS`, not matching `^[\d./\-: \s]+$` (dates/phones/times).

Returns the raw line (preserving case).

## 6. Keyword Map — `bank_import.KEYWORD_MAP`

```python
KEYWORD_MAP: dict[str, tuple[str,str]] = {
  "lidl": ("Groceries","Groceries"),
  # ... about 150 entries ...
  "interest": ("Loans & Debt","Interest"),
}
def categorize_expense(description: str) -> tuple[str,str]:
  # NFC, lowercase; insertion order; the first keyword with no letter
  # directly before or after it wins
  return "Other","Miscellaneous"
```

* **Key** is a lowercase word or several words (`"burger king"`, `"bolt food"`, `"world class"`, `"amazon prime"`), matched as whole words: a letter directly before or after it means no match, digits and symbols are allowed (`LIDL0183`, `NETFLIX.COM`). Plural forms, other endings and one-word names (`"taxes"`, `"kredita"`, `"glovoapp"`) need their own entry.
* **Phone twin**: `mobile/core/src/bankImport.ts` holds the same map and rule. After a change, edit both and run `tools/bankimport_fixtures.py`.
* **Order matters**: first matching keyword wins (dict insertion order). Shadowing example: `"bolt"` before `"bolt food"` would shadow — current map puts `"bolt food"` first in its block, so Food Delivery wins over Taxi/Uber when the description is `bolt food`. Be careful when adding.
* **Coverage** (categories): Groceries, Dining Out (Restaurants & Takeaway / Food Delivery / Coffee & Snacks), Transport (Taxi/Uber, Fuel, Public Transit, Parking), Housing & Utilities (Rent, Electricity, Gas, Water, Internet, Phone), Health (Gym, Pharmacy, Doctor, Dental), Entertainment (Streaming, Cinema, Concerts, Hobbies), Shopping (Clothing, Haircut), Subscriptions & Software, Fees & Taxes, Loans & Debt.
* **Default fallback**: `("Other","Miscellaneous")` — not a separate "Groceries default"; every unknown merchant maps to Other. The forecasting fallback chain's final fallback is therefore Other, verified in `categorize_expense`.
* Pure function — safe to call from any thread, no I/O.

## 7. Learned Categorizer — `forecasting.py` 585-1000

### 7.1 Model classes

* `_CategorizerModel` — global category classifier; trains per-category `_SubcategorizerModel` instances.
* `_SubcategorizerModel` — per-category subcategory classifier; trained only on rows of that single category with a non-empty `subcategory`.

### 7.2 Training

| Param | Value |
|---|---|
| Text | `_prepare_texts`: lower case, with the merchant name from `domain/merchant.py` in front |
| Vectorizer | `_build_vectorizer`: `FeatureUnion` of word TF-IDF (1-2 grams) and character TF-IDF (`char_wb`, 3-5 grams) |
| Classifier | `LogisticRegression(max_iter=500, class_weight="balanced")`; subcategory models without the class weight. From 50 rows on (and 3 categories, or 2 subcategories) it is wrapped in `CalibratedClassifierCV(cv=3)` |
| Min rows (global) | `len(expenses_df) >= 10` **and** `category.nunique() >= 2` **and** `len(df) >= 10` after dropping NA descriptions/categories |
| Min rows (sub) | `len(df) >= 8`, `subcategory.nunique() >= 2`, and ≥ 8 non-empty subcategories after filtering |
| Version | `CATEGORIZER_MODEL_VERSION = 4` — bump when training pipeline changes to invalidate all cached models |
| Thresholds | `CATEGORY_CONFIDENCE = 0.5`, `SUBCATEGORY_CONFIDENCE = 0.4`; the active version can raise the category threshold with its `auto_threshold` metric (see 7.4) |

`_CategorizerModel.train(df)`:
* Ensures `subcategory` column exists (`assign(subcategory="")` if missing).
* Drops rows with NA description/category.
* Fits the vectorizer on `_prepare_texts(description)` → classifier `fit`.
* Records `self.categories = list(clf.classes_)`, `trained_rows = len(df)`.
* Then for each `cat, grp in df.groupby("category")`: `sm = _SubcategorizerModel(); if sm.train(grp): self.sub_models[cat]=sm`.

`_SubcategorizerModel.train(df)` filters `df[df["subcategory"].fillna("").str.strip() != ""]` then fits its own vectorizer and classifier.

Both return `False` (no exception) when requirements aren't met or sklearn import fails.

### 7.3 Prediction

* `_CategorizerModel.predict(text)`: `vec.transform(_prepare_texts([text])) → clf.predict_proba → argmax` → `(category, prob)`; returns `(None,0.0)` if untrained.
* `_SubcategorizerModel.predict(text)`: same for subcategories.

### 7.4 Dataset fingerprint & caching

```python
def _dataset_fingerprint(expenses_df) -> str:
  # "empty" if empty
  df = expenses_df[["description","category","subcategory"]].dropna(subset=[...])
  # lower+strip each triple, sort, join as "d|c|s"
  digest = md5("\n".join(sorted(f"{d}|{c}|{s}" ...)).encode()).hexdigest()
  return f"{len(df)}|{digest}"

@st.cache_resource(max_entries=8)
def get_categorizer(user_id=None, model_version=CATEGORIZER_MODEL_VERSION, fingerprint="") -> _CategorizerModel:
  return _CategorizerModel()  # trained by _active_categorizer or train_candidate
```

* Fingerprint is over **(description, category, subcategory)** triples, lowercased+stripped, sorted, MD5-hashed, prefixed with row count. Any addition, deletion, or correction (category **or** subcategory) changes the hash.
* `@st.cache_resource` keys on **all three args** (`user_id`, `model_version`, `fingerprint`): different users never share training data; bumping `CATEGORIZER_MODEL_VERSION` discards all cached models.
* A cached model is ready when `model.trained_fingerprint == fp`. The stamp is set after the training, and a lock lets requests wait for one training of the active version instead of using a half-trained model.
* **A new model does not serve suggestions by itself.** `train_candidate` registers it as a candidate version in `ml_models` (`ml/registry.py`), together with the rows it was trained on. It runs in the daily jobs (`services/daily_jobs.py`), a minute after the app starts and then every hour when the expenses changed, never in a request (NJO-142). Suggestions only read: they come from the version that the user activated in Settings, trained once per app start from its stored rows. Without an active version, the keyword map decides.
* **Test of a version (`_categorizer_metrics`, NJO-141).** The labelled rows are sorted by date; a model is trained on the older 80 % and tested on the newest 20 %. `test_rows` is the size of the test, 0 when there was none (under 12 labelled rows, one category in the older rows, or an error). `auto_threshold` is stored only when some confidence reached 95 % correct. A version with `test_rows` and without `auto_threshold` can be activated, but the keyword map decides (`categorizer_doubt`) and Settings gives the reason. A version from before NJO-141 has no `test_rows` and keeps its stored threshold: its training rows have no dates, so it cannot be tested again.
* `clear_categorizers()` → `get_categorizer.clear()` (drops all 8 entries). Called on logout and on account deletion.

### 7.5 Fallback chain — `suggest_category_and_subcategory`

```
kw_cat, kw_sub = categorize_expense(text)

model, threshold = _active_categorizer(expenses_df, user_id)
if model is None or model.clf is None:   # no active version, no passed test, or not trained
  return kw_cat, kw_sub, 0.0, 0.0

cat, cat_conf = model.predict(text)
if cat_conf < max(CATEGORY_CONFIDENCE (0.5), threshold):
  return kw_cat, kw_sub, 0.0, 0.0   # classifier not confident → keyword decides BOTH

# classifier wins the category
sub, sub_conf = "", 0.0
sm = model.sub_models.get(cat)
if sm is not None:
  s, sc = sm.predict(text)
  if sc >= SUBCATEGORY_CONFIDENCE (0.4): sub, sub_conf = s, sc

if not sub and kw_cat == cat and kw_sub:
  sub = kw_sub; sub_conf = 0.0      # keyword refinement when categories agree

return cat, sub, cat_conf, sub_conf
```

* `cat_conf` is the classifier probability when it decided the category, else `0.0`.
* `sub_conf` is the submodel probability when it decided the subcategory, else `0.0`.
* `suggest_category` uses the same `_active_categorizer` with a single `min_confidence` threshold. `pick_manual_suggestion` is the variant for the manual expense form.

> **Fallback summary:** **activated ML version (TF-IDF+LR) → keyword map (`KEYWORD_MAP`) → `Other/Miscellaneous`**. The "Groceries default" mentioned in some briefs does **not** exist — the verified default is `Other/Miscellaneous` from `categorize_expense`.

## 8. Receipt Pipeline — `analyze_receipt`

```python
def analyze_receipt(image_bytes, expenses_df=None, user_id=None, user_locale=None,
                    default_currency="EUR", *, ocr_runner=None, ocr_engine_version=None) -> dict
```

The order of the steps is in the diagram in §2. Details:

* `receipt_result` (`ReceiptResult`) holds the best candidate for `total`, `merchant`, `date` and `currency`, each with a confidence and reasons, and up to 3 alternatives. The UI marks fields below `LOW_CONF` (0.55).
* `amount` and `merchant` come from these candidates. When one is missing, `guess_total_amount` or `guess_merchant` fills it with low confidence.
* The category block runs only with a merchant. The classifier result is used from `CATEGORY_CONFIDENCE` on, else `categorize_expense(merchant)` with `source="keywords"`.
* A cached result gets a new category suggestion from the current expenses.
* An injected `ocr_runner` switches the cache off (used by tests and benchmarks).
* OCR and image problems do not raise: the function returns a dict with `ok=False` and a `reason`.
* Telemetry fields: `source` (`"classifier"`|`"keywords"`|`None`), `model_version`, `subcategory_source`/`subcategory_confidence`.
* UI contract: result is an **editable prefill** — user accepts, edits, or rejects before anything is saved.

Bank import carries its own telemetry per row (`_suggest_source/conf/cat/sub...`) for the same acceptance measurement.

## 9. Error & Timeout Handling

* RapidOCR not available or failed → Tesseract fallback, with `fallback_code` set; the page shows which engine was used.
* RapidOCR and Tesseract both missing → `{ok:False, reason:"ocr_not_installed"}`.
* Tesseract exception / 30 s timeout → `(None,"ocr_failed")` → same path.
* Broken, too large or too long image → `{ok:False, reason:"invalid_image"}` without any OCR.
* No amount found → `amount=None` (field left blank in prefill).
* No merchant found → `merchant=None`, category block skipped (category stays `None`).
* Categorizer untrained / low confidence → keyword fallback; unknown keyword → `Other/Miscellaneous`.
* Images kept **in memory only**, never written to disk by the app. The result cache holds results, not images.

## 10. Key Tests

| File | What it proves |
|---|---|
| `tests/test_ocr.py` | EU/US/plain/comma-decimal/Serbian-thousands amounts, date stripping, total-key proximity vs largest-amount fallback, merchant noise skipping, `analyze_receipt` without Tesseract, keyword fallback path (`LIDL → Groceries`), process timeout |
| `tests/test_ocr_extraction.py`, `tests/test_ocr_extractors_v2.py`, `tests/test_ocr_documents.py` | field extractors, confidence and line items |
| `tests/test_ml_registry_feedback.py`, `tests/test_desktop_ml.py` | versions per user, explicit activation, suggestions of the active version after new expenses |
| `tests/test_desktop_activity_receipts.py` | desktop receipt routes |
| `tests/test_categorizer_background.py` | a preview or suggestion neither trains a candidate nor writes, the training job, overlapping runs, app closed or account deleted during the training |
| `tests/test_categorizer_cache.py` | fingerprint changes on category edit / subcategory edit / row delete, edited labels retrain immediately (no stale cache), cache keyed by `(user_id, version, fingerprint)` with isolation, `clear_categorizers` drops all models |

## 11. When Changing Categorization or OCR

* **New keyword**: append to `KEYWORD_MAP` — order matters for overlapping substrings; put the more specific multi-word key first; re-run `test_bank_import` keyword tests.
* **Training change** (vectorizer params, thresholds, model class): **bump** `CATEGORIZER_MODEL_VERSION` so old cached models are discarded; update the thresholds table above; add a version-migration test if needed.
* **Tesseract path change**: add to `_find_tesseract` candidates or registry enumeration; never remove PATH-first check — it covers Docker/Linux where Registry doesn't exist.
* **OCR timeout**: `_OCR_TIMEOUT_S` is 30; the caller waits for the Tesseract process, so a higher value makes the page or request wait longer in the worst case. Keep the timeout argument: it stops the process.
* **New total keyword language**: extend `_TOTAL_KEYS` and add an `extract_amounts` + `guess_total_amount` test.

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
