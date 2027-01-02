# Import Pipeline — Bank CSV & PDF Statement Ingestion

> **Note (2026-12-28):** the Streamlit app was removed (NJO-19, ADR-035). Passages below about `app.py`, `app_pages/`, `queries.py`,
> `insights.py`, `st.*` or a rerun are history. `bank_import.py` is now `services/bank_import_commands.py`. The calculations, the rules and the "Desktop app" notes are current.

> **Owner:** Agent 6 — Ingestion Pipeline
> **Sources of truth:** `services/bank_import_commands.py` (parsing, checks and saving), `bank_import.py` (629, Streamlit page), `pdf_import.py` (562), `app_pages/bank_import_view.py` (7), `queries.py`, `db.py`, `utils.py`

## 1. Purpose & Scope

Covers every bank-statement import path that turns an uploaded file into
persisted expenses: CSV (Revolut / N26 / Wise / generic), PDF (bordered &
borderless tables plus plain-text fallback), shared normalisation, human
review, dedup, FX conversion, and cache invalidation. Receipt OCR is
documented separately in `ocr-and-categorization.md`.

Out of scope: receipt photo OCR (see companion doc), recurring / income /
savings flows, market-price fetching.

**Desktop app:** `desktop_ui/src/app/ImportPage.tsx` uses `POST /api/web/v1/activity/import/parse` and `/activity/import/apply` (`server/desktop/activity_import.py`), which call `preview_bank_import` and `apply_bank_import` in `services/bank_import_commands.py`. The legacy page calls `apply_reviewed_import` in the same module, so both apps save rows with the same code. The parsing helpers (`detect_bank_format`, `normalize_bank_csv`, `_to_numeric_locale`, `KEYWORD_MAP`, ...) exist twice, in `bank_import.py` and in the service: a fix must go into both. Purchase emails are a separate source: `server/desktop/activity_email.py`, `EmailCandidates.tsx`, `services/mail_ingestion.py`.

## 2. Supported Banks & File Types

| `bank_format` | Trigger columns (`detect_bank_format`) | Amount column | Currency column | Date column |
|---|---|---|---|---|
| **revolut** | `"Started Date"` in lower-cased headers | `"Amount"` (pos 5) | `"Currency"` | `"Started Date"` |
| **n26** | `"Amount (EUR)"` anywhere | first column with `"amount"` | hardcoded `"EUR"` | `"Date"` |
| **wise** | `"Source amount"` / `"Source currency"` | `"Source amount (after fees)"` → `"Amount"` | `"Source currency"` | `"Date"` |
| **generic** | fallback | separate debit and credit columns → credit minus debit; else first header with `amount`, `value`, `sum`, `total`, `iznos`, `betrag`, ...; else a single debit or credit column; else `ImportFileInvalid`. Never a balance (`Stanje`, `Saldo`, `Balance`) or a date column (NJO-133) | a code in the amount header (`Iznos (RSD)`), else `"currency"`, or `Valuta`, `Währung`, `Moneta` when the values are codes; several that disagree, or none → blank (NJO-194) | first `"date"`, else `datum`, `buchungstag`, ..., else col 0 |
| **pdf** | file extension `.pdf` | pdfplumber table / text parse | `find_statement_currency` (see §6.3) | pdfplumber parse |

* Upload widget (`render_bank_import_page`): `st.file_uploader(..., type=["csv","pdf"])`, 20 MB limit (`MAX_UPLOAD_MB`). In the Streamlit app, `maxUploadSize = 10` in `.streamlit/config.toml` stops the upload earlier, at 10 MB. The desktop route uses the 20 MB limit.
* PDF branch: `extract_transactions_from_pdf(uploaded.getvalue())` → same normalized frame as CSV; empty result → warning and early return.
* CSV branch: delimiter sniffed via `csv.Sniffer` (`,`, `;`, `\t`) with `sep=None, engine='python'` fallback — EU `;` + `,` decimal files parse without re-export. Header detection is case-insensitive (`cols = [c.lower() for c in df.columns]`).

### Header normalisation

* `_pick(df, names, fallback_idx)` — first matching name wins, else positional fallback; returns empty Series if neither exists.
* Generic fallback searches by substring: date ← `"date"`, description ← `"desc" | "payee" | "merchant" | "name" | "detail"`, amount ← `"amount" | "value" | "debit" | "credit" | "sum" | "total" | "iznos" | "betrag" | ...`, currency ← see the table.
* All currencies go through `_clean_currency`: `fillna("") → str → strip() → upper()` — never NaN. Empty/blank is left as `""` so the downstream "Statement currency" selector can fill it (§5).

## 3. CSV Dialect, Locale & Date Handling

### Numeric locale (`_to_numeric_locale`)

`_plain_number` first rewrites other notations (NJO-146): spaces for thousands (`1 234,56`, also no-break spaces), the long minus (`−12,50`), brackets (`(12.50)` = -12.50) and a minus at the end (`12,50-`). An amount with a currency sign or code (`€12.50`, `12.50 EUR`) is not read, because the row would silently get the statement currency; it is counted as unreadable.

Then four notations are handled in one path:

1. **Pure dot-thousands** (Serbian `1.234`): pure 3-digit dot groups → dots stripped, unless `dot_decimal` is set. `_dot_is_decimal` sets it per file (NJO-145): `12.345` is 12.345 when another amount can only have a dot for decimals (`12.50`, `1,234.56`, `0.125`), or in a Revolut, N26 or Wise file without a comma for decimals; it is 12,345 when the file has a comma for decimals or no sign of either. A file with signs of both, or with a dot for decimals only in the balance, raises `ImportFileInvalid`. `_read_csv_dataframe` reads every cell as text, so that pandas cannot turn `2.350` into 2.35 first.
2. **Both separators**: last separator is the decimal (`1.234,56` → EU, `1,234.56` → US) per token.
3. **Single comma**: `12,50` → `12.50` per token, but `1,234` (pure 3-digit comma groups) → 1234. A leading sign is kept.
4. **Fallback**: `pd.to_numeric` on raw, filled by per-value `conv`.

### Date parsing (`_parse_date_series` → `pdf_import._parse_date_token`)

* **ISO first** — `_DATE_ISO_RE = \b(\d{4})[-./](\d{1,2})[-./](\d{1,2})\b` → `datetime(y,m,d)`. Short-circuits before ambiguous handling.
* **Ambiguous** — `_DATE_AMBIG_RE = \b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b` with **day-first heuristic**:
  * `a > 12 and b <= 12` → `d=a, mo=b` (dd/mm)
  * `b > 12 and a <= 12` → `mo=a, d=b` (mm/dd — only when first token could be a month)
  * both ≤ 12 → default **day-first** (`d=a`).
* **2-digit year pivot**: `y <= 50 → 2000+y` else `1900+y`.
* Invalid dates → `None`, then `dropna(subset=["date","amount"])` discards the row. For CSV files `normalize_bank_csv` puts the number of such rows in `attrs["unreadable"]`, the preview returns it as `counts.unreadable`, and the Import page shows it. Rows with an empty amount (or only a dash) are not counted. Regression tests: `05/02/2025` → Feb 5, not May 2; `13/02/2025` → Feb 13; Wise `05-02-2025` → Feb 5.

## 4. PDF Pipeline — Tables First, Text Fallback

### 4.1 Page loop (`extract_transactions_from_pdf`)

```
for each page:
  for settings in _TABLE_SETTINGS:
    tables = page.extract_tables(settings)
    parsed = parse_table_rows(t) for t in tables
    if any parsed: extend all_rows, break  # stop trying text on this page
  if nothing parsed:
    text = page.extract_text() or ""
    extend parse_text_lines(text)
return DataFrame(all_rows, columns=[date,description,amount,currency]).dropna(...)
```

* `_TABLE_SETTINGS` (in order):
  1. **lines** — `{vertical_strategy:"lines", horizontal_strategy:"lines"}` for ruled PDFs.
  2. **text** — `{vertical_strategy:"text", horizontal_strategy:"text", snap/join/text_*_tolerance: 3-4}` for borderless PDFs (second call only if the first yielded no transactions).
* `_extract_tables` wraps `TypeError` (mocks / old pdfplumber without settings arg) and generic exceptions → `[]`.
* `pdfplumber.open` failure → warning log + empty frame with correct columns.

### 4.2 Column-role detection (`_classify_columns`)

Scans **header rows only** (rows before the first dated row):

| Role | Vocabulary (`re.IGNORECASE`) |
|---|---|
| `balance` | `balan|saldo|stanje|sold|solda|available|verfügbar|bilan|solde|kontostand|салдо` |
| `debit` | `debit|soll|belast|zadužen|zaduzen|terećen|terecen|duguje|должи|\bout\b|withdrawal` |
| `credit` | `credit|haben|gutschrift|prihod|potraž|potraz|potražuje|...|побарува|\bin\b|deposit` |
| `date` | `\bdate\b|datum|датум|dátum|booked|posting` |
| `amount` | `\bamount\b|iznos|износ|betrag|montant|importe|summe|promet|промет` |
| `description` | `description|opis|опис|details|narrative|transaction|svrha|namena|намена` |

Covers English, Serbian (Latin), Macedonian (Cyrillic), German. Roles assigned per column from the joined header text.

### 4.3 Noise & balance filtering

* `_HEADER_WORDS` set (date/description/debit/... plus Serbian/Macedonian/German terms) — excluded from description candidates.
* `_NOISE_RE` — opening/closing/carried forward/bf/cf/balance/saldo/.../page N/statement period/IBAN/SWIFT/www./tel/VAT/tax id/total/subtotal/suma/ukupno/totaal — matched case-insensitively; headerless-path also checks `_is_noise(cell)` before accepting a description token. Noise lines without a date are never continuations.
* `_BALANCE_WORDS` columns are **skipped entirely** during amount extraction.
* Balance without a header (`_detect_balance_column`, NJO-152): used only when no header was classified as `balance`, with ≥ 3 dated rows. A column with a known header is never taken. The balance is the column (filled on ≥ 70 % of dated rows) whose step from row to row is the amount in another column, for at least half of the steps, with the oldest or the newest row first. Without such a column, it is the last of two or more numeric columns, when its values are ≥ 80 % monotonic. One lone numeric column is the amount.

### 4.4 Debit vs credit vs amount (§ parse_table_rows)

* Each amount cell is signed by its column role: `debit → -abs(a)`, `credit → abs(a)`, `amount → as-parsed`.
* Cells in `description` columns are **never amount-parsed** (prevents `PAYMENT REF 1234` → 1234).
* Headerless amount cells count only when `_is_pure_amount_cell(cell)` — whole cell, after iteratively stripping parentheses / trailing minus / currency symbols **and codes** (EUR/RSD/…), and rejecting dates, matches `_AMOUNT_RE.fullmatch`.
* Filters: `amount == 0` or `abs(amount) > 1_000_000` → dropped (same threshold as `MAX_AMOUNT`). Amount core detection is per-value/per-cell, never column-wide, so mixed `1.200` (1200) and `1.50` (1.50) both parse correctly (INTEGRATION-B-001 fix).

### 4.5 Amount parsing (`_parse_amount_token` + `_parse_amount_core`)

* Normalises typographic minus (`\u2212/\u2013/\u2014` → `-`), NBSP → space.
* **Parenthesised negatives** `(45.00)` → `-45.00`.
* **Trailing minus** `45.00-` → `-45.00` (accounting style). Brackets, this minus and the currency are removed in any order (`_strip_sign_and_currency`, NJO-152), so `20,00- RSD` and `RSD (20,00)` are -20.00.
* Strips currency symbols **and codes** (`EUR`, `RSD`, `USD`, …) from either end (`_CURRENCY_SYMBOLS` + `_CURRENCY_CODE_STRIP_RE`) so headerless cells like `"1.234,56 EUR"` are recognised; iterative strip handles both orders.
* **Space for thousands** in a table cell (`_CELL_SPACE_THOUSANDS_RE`, NJO-149): `-2 350,40` → -2350.40, also with no-break spaces or a line break inside the number. A cell holds one number, so the rule for text lines in §4.6 is not needed. Without a header for the column, a whole number needs a sign in front (`-2 350`), because `123 456` can be a reference number. The space in `- 20,00` is removed too, so the minus is kept.
* **Date guard**: full ISO match or `_parse_date_token(m.group(0)) is not None` → not an amount (prevents `2025-01-02` → 2025).
* Core numeric: same locale logic as CSV — both separators → last is decimal; single-dot with all trailing groups len 3 → thousands; single-comma likewise.

### 4.6 Text-line fallback (`parse_text_lines`)

* Strips dates before scanning amounts (dates must not parse as amounts).
* Noise lines (`_is_noise`) without a date are skipped and do not clear a pending wrapped transaction; a new dated line does.
* Bare amount fragment on its own line completes the previous `pending_tx` (date+description without amount → joined to amount on next line). `_is_real_amount_token` rejects short integers such as page numbers. Filtered if zero/huge.
* Wrapped description continuation appended to `out[-1]["description"]`.
* Trailing-balance heuristic: 2+ amounts on a line → first is transaction amount, last is running balance (discarded).
* Numbers in the description (`_money_tokens`): numbers with decimals or a leading minus count first, then numbers with a thousands separator, then plain whole numbers. Numbers that are not used, such as a shop number, stay in the description (NJO-137).
* Space as thousands separator (`_join_space_thousands`, NJO-147): `2 350,40` is joined to 2,350.40 only when the text pages of the statement show that the bank writes a space for thousands: a sign, another amount or a balance title stands in front of such a number, more often than numbers like `2.350,40` or `2350,40` occur. Without such a sign, `2` stays in the description and the amount is 350.40. In `MAXI 123 350,40 97 299,20`, the step between two balances shows if the amount is 350.40 or 123,350.40; without a match, the longer number is used.

## 5. Normalised Frame Schema

Every path converges to:

| Column | Type | Notes |
|---|---|---|
| `date` | `datetime.date` (via `_parse_date_token`) | ISO → ambiguous day-first |
| `description` | `str` ("" if missing) | never amount-parsed when role=description |
| `amount` | `float` (signed in PDF, negative=debit in CSV) | locale-aware, zero/huge filtered |
| `currency` | `str` (upper, `""` when unknown) | PDF from `attrs["statement_currency"]`; CSV via `_clean_currency` |
| `category` | `str` (filled post-normalisation) | classifier → keyword fallback |
| `subcategory` | `str` | same chain |
| `_suggest_*` | hidden telemetry columns | see §7 |

`normalize_bank_csv` returns `out.dropna(subset=["date","amount"])`; PDF path does the same.

## 6. Human Review → Persist → Invalidate

### 6.1 Debit filtering

* Detect `has_both_signs` (any negative **and** any positive). If true, show checkbox *"My bank exports debits as POSITIVE"* (`key="bank_invert_sign"`) — toggling flips which sign is treated as expenses. Expenses are then `abs()`.
* Single-sign statements: the present sign is treated as expenses, unless the direction is known: separate debit and credit columns, only a credit column, the Revolut format (`attrs["sign_known"]`), or Invert amounts is selected. Then a file with only incoming payments gives an empty list (NJO-139).
* The rows with the other sign are not imported. The preview returns their number as `counts.incoming` and their sum for each currency as `incoming_totals`, and the Import page shows both. Shown rows + incoming rows = readable rows with an amount other than 0.

### 6.2 Auto-categorisation before review

`suggest_category_and_subcategory(user_exp, desc, user_id)` per row (see companion doc). Results stored as `category`, `subcategory` plus hidden `_suggest_source`, `_suggest_conf`, `_suggest_cat/sub`, `_suggest_sub_source/conf` for telemetry.

### 6.3 Statement currency & FX (legacy page)

* The preview returns `currency_source` (NJO-194): `column` (each row has its own), `text` (an amount header, or the text of a PDF), `user` or `unknown`. The user's choice fills empty cells and replaces a currency from the text, never one from a column. With `unknown`, `statement_currency` is only a proposal (the default currency); the Import page keeps the import off until the user confirms a currency, and then parses the file again with it.
* PDF: `find_statement_currency` reads the lines with a label (`Valuta`, `Currency`), the title (`Izvod`, `Statement`, `Račun`) or money headers. `din` means RSD. Amounts with a code do not count. Two codes, or a code only after the first transaction, mean unknown.
* CSV: one distinct known code also fills the empty cells. Otherwise empty cells mean `unknown`, with the user's `settings.default_currency` as the proposal (EUR if not in `SUPPORTED_CURRENCIES`).
* User picks `stmt_cur` via `st.selectbox(key=f"stmt_cur_{name}_{size}")`:
  * PDF: `expenses_only["currency"] = stmt_cur`.
  * CSV: `fillna(stmt_cur).replace("", stmt_cur)` — empty/NaN cells inherit the statement currency.
* EUR conversion: `expenses_only["amount_eur"] = _to_eur_amount(amount, currency, rates)` row-wise:
  * `_to_eur_amount`: NaN/blank → EUR; known code → `amount / rates[code]` rounded to 4 dp; unknown non-empty → `NaN` so the row is skipped at save (never silently 1:1). `rates` is `get_rates(settings)` from `domain/money.py` (1 EUR = X).
* Unknown codes warned; NaN `amount_eur` rows show as NaN in the editor and are rejected at save.

### 6.4 Editable review

`st.data_editor(review, num_rows="fixed", hide_index=True)` with:

* `DateColumn` (date), `TextColumn` (description), `SelectboxColumn` (category ∈ `CAT_LIST`, subcategory ∈ `ALL_SUBCATS`, currency ∈ `SUPPORTED_CURRENCIES`), `NumberColumn` (amount, %.2f), `CheckboxColumn` (include, default True).
* Hidden telemetry columns rendered as `None` (not shown).
* `amount_eur` hidden (recalculated at save from edited amount/currency, never carried forward).

### 6.5 Save & dedup

On **Import N expenses** click, `_save_edited_rows` pairs each included row with its suggestion and calls `apply_reviewed_import(user_id, rows, rates)`. The desktop route calls `apply_bank_import(user_id, rows, idempotency_key, statement_currency)`; there the server takes the rates from the settings and makes the suggestions again. Both use `_apply_import`, in one transaction:

1. With an idempotency key, claim it first. An exact retry returns the stored result.
2. `_prepare_row` checks each row: positive amount, known category and subcategory, non-empty description, valid date, known currency, and `0 < amount_eur <= MAX_AMOUNT`. `amount_eur` is always recalculated with `_to_eur_amount` from the **edited** values. A failed check counts as `skipped_invalid`.
3. Count the keys of the stored, non-deleted expenses: `_dup_key` = `(date, description with single spaces in lower case, round(amount, 2), currency)`, with the original amount and currency, so a new exchange rate changes nothing. Each stored expense matches one row (`_take_tracked`); a matched row counts as `skipped_duplicate`, and further equal rows are imported. The page also sends the duplicates that the user left out (`skipped_duplicates`), so the import counts the same rows as the preview.
4. Write each row in its own savepoint with its ML telemetry (`suggest_*`), `notes="Imported from bank statement"` and one audit entry. A row that raises is rolled back alone and counts as `failed`.
5. Bump the data revision once, in the same transaction, if any row was imported. After the commit, record the suggestions in `ml_feedback_events`.

The result has `summary` = `{imported, skipped_duplicate, skipped_invalid, failed}`, the new `revision` and up to 10 `affected_ids`. The Streamlit page copies the revision into its session snapshot, so the next read is fresh.

> **Dedup signals (three layers):**
> 1. **Cross-DB**: date + normalised description + original amount and currency against all stored, non-deleted expenses.
> 2. **Within-upload**: equal rows are counted, not merged. With n equal rows and m stored ones, max(n - m, 0) are imported.
> 3. **Pre-filter**: `normalize_*.dropna` + zero/huge amount filters remove malformed rows before review.

> **No STOP sentinel:** bank import uses dedup keys, not a `STOP` row marker. Any "STOP" string in a file is treated as an ordinary description (and likely dropped for lacking a parseable amount).

## 7. Wrapper Page

`app_pages/bank_import_view.py` (7 lines) is a thin delegator:

```python
import streamlit as st
from bank_import import render_bank_import_page
user_id = st.session_state.user_id
render_bank_import_page(user_id, st.session_state.rates)
```

Named `bank_import_view.py` so it doesn't shadow the top-level `bank_import` module. All logic lives in `bank_import.render_bank_import_page`.

## 8. Error & Empty Handling

* `MAX_UPLOAD_MB` exceeded → `st.error`.
* `pd.read_csv` exception → `st.error`.
* `normalize_bank_csv` exception → `st.error` + empty frame with correct columns. In the service, a bad file raises `ImportFileInvalid`, `ImportTooLarge` or `ImportUnsupportedType`, which the desktop route turns into an error response.
* PDF open / page `extract_tables` / `extract_text` exceptions → warning / empty list, never crash.
* Empty `normalised` → `"No valid rows found"` warning.
* No debit rows → info/warning paths (single-sign handled gracefully).
* Unknown currency → NaN EUR, row skipped unless user edits currency before save.

## 9. Key Tests

| File | What it proves |
|---|---|
| `tests/test_bank_import.py` | format detection, Revolut/N26/Wise/generic normalisation, day-first dates, Serbian dot-thousands (1.234→1234), empty-but-present currency → `""` not NaN, `_clean_currency` never NaN, EUR recalculation from edited values, duplicate count of equal rows, NaN amount rejection, unknown currency → NaN→skip, suggestion telemetry, rollback when the revision bump fails |
| `tests/test_desktop_activity_import.py` | desktop preview and apply routes |
| `tests/test_pdf_import.py` | EU/US/ISO dates & amounts, comma decimals, Serbian thousands, parenthesised/trailing-minus/currency-symbol amounts, date≠amount guards, day-first heuristic, 2-digit year pivot, column classification (Serbian headers), balance-column ignore + balance without a header, debit=- / credit=+, zero/huge filters, `PAYMENT REF 1234` not misread as amount, trailing-balance uses first amount, wrapped description continuation, noise skip, borderless text-strategy fallback, mocked `extract_transactions_from_pdf` tables & text paths |

## 10. When Changing This Pipeline

* **New bank**: add a branch in `detect_bank_format` + `normalize_bank_csv`; add header-name aliases to the generic fallbacks; keep `_clean_currency` empty→blank invariant.
* **New PDF language**: extend `*_WORDS` regexes + `_HEADER_WORDS` set; cover both Latin and Cyrillic where applicable; add a `_classify_columns` test.
* **Amount/date heuristics**: keep `_parse_amount_core` and `_parse_date_token` shared — CSV and PDF both call them. Any change needs both `test_bank_import` and `test_pdf_import` updates.
* Never persist `amount_eur` from the editor — always recalculate via `_to_eur_amount`.

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
