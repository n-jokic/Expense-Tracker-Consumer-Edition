# Forecasting & Anomalies — Agent Intelligence Contract

> **Note (2026-12-28):** the Streamlit app was removed (NJO-19, ADR-035). Passages below about `app.py`, `app_pages/`, `queries.py`,
> `insights.py`, `st.*` or a rerun are history. `bank_import.py` is now `services/bank_import_commands.py`. The calculations, the rules and the "Desktop app" notes are current.

> **Source of truth:** `forecasting.py` + `app_pages/forecast.py`; the desktop app reads the same helpers through `services/finance_queries.py`
> **Tests:** `tests/test_forecasting.py`, `tests/test_forecast.py`, `tests/test_forecast_scenarios.py`, `tests/test_ml_improvements.py`, `tests/test_anomaly_phase4.py`, `tests/test_desktop_insights.py`
> **Owner:** Agent 7 — Intelligence (Forecasting / Insights / LLM)
> All models run **server-side** (Streamlit server or desktop server). The desktop page and the phone only render results.
> Every model **degrades gracefully** — never crashes the page.

---

## 1. Purpose & Scope

`forecasting.py` provides these server-side ML helpers:

| # | Helper | Library | What it does |
|---|--------|---------|---------------|
| 1 | **Next-month forecast** | `statsmodels.tsa.holtwinters.ExponentialSmoothing` + simple candidates (last month, means, EWMA, hybrid) | Point + band for total spend, with the model chosen by backtest; ETS per category |
| 2 | **Anomaly detection** | `sklearn.ensemble.IsolationForest` | Flags unusual transactions |
| 3 | **Learned categorizer** | `TfidfVectorizer` (word + character n-grams) + `LogisticRegression`, optional calibration | Predicts `category` (and per-category `subcategory`) from `description` |
| 4 | **Subscription detection** | pure pandas | Finds merchants that repeat weekly, monthly, quarterly or yearly |
| 5 | **Month-pattern clustering + budget recommender** | `sklearn.cluster.KMeans` / `numpy.polyfit` | Clusters months by category-mix; suggests next-month budgets |
| 6 | **Projection helpers** | pure Python | Cycle burn rate, budget status, naive band, fixed/discretionary split, savings scenario (`period_days` … `savings_scenario`) |

`market_data.py` is treated as **optional intelligence input** (portfolio holdings) — it does not drive forecasts but shares the same "free-source, stale-safe" philosophy (see §8).

---

## 2. Forecasting Internals — ETS (Holt-Winters)

### 2.1 Helpers

```python
MIN_HISTORY_MONTHS = 6
MIN_ROWS_FOR_ANOMALIES = 20
```

#### `_monthly_totals(expenses_df) -> DataFrame[ym, amount_eur, ds]`
- Copies `expenses_df`, adds `ym = date.dt.to_period("M")`.
- Groups by `ym`, sums `amount_eur`, adds `ds = ym.dt.to_timestamp()`, sorted by `ds`.
- Returns empty DataFrame when input is `None`/empty.

#### `_elapsed_months(t) -> int`
- **Calendar months spanned**, not row count: `int((t["ym"].max() - t["ym"].min()).n) + 1`.
- Six purchases spread over three years = **36 months** of elapsed history — not six. This is the gate for `MIN_HISTORY_MONTHS`.
- Returns `0` for `None`/empty.

### 2.2 `_ets_forecast(expenses_df) -> (point, lower, upper)`

Full decision table (every guard returns `(None, None, None)`):

| Guard (in order) | Condition | Rationale |
|------------------|-----------|-----------|
| Elapsed history | `_elapsed_months(_monthly_totals(df)) < 6` | Not enough calendar coverage — fallback |
| Missing month | `series.isna().any()` after reindex | **Never interpolate.** A month with no rows is a gap, not zero spend |
| Zero history | `float(series.sum()) <= 0` | All-zero spending is no signal |
| Degenerate fit | `not math.isfinite(raw_fc) or raw_fc < 0` | Statsmodels can return `nan/inf/negative` on sparse data |
| Import/runtime | `ImportError / OSError / any Exception` | `statsmodels` missing or fit failed |

Detailed steps when guards pass:

```python
idx    = pd.period_range(t["ym"].min(), t["ym"].max(), freq="M")
series = t.set_index("ym")["amount_eur"].reindex(idx).astype(float)
# isna / sum guards here
ts    = pd.Series(series.values, index=idx.to_timestamp())
model = ExponentialSmoothing(ts, trend="add", initialization_method="estimated").fit()
raw_fc = float(model.forecast(1).iloc[0])
# finiteness guard here
fc = raw_fc
sd = float(model.resid.std()) if len(model.resid) else 0.0
return fc, max(fc - 2*sd, 0.0), fc + 2*sd   # 2-σ band, lower clamped at 0
```

Key contracts:
- **Series reindex:** `period_range(min, max, freq="M")` + `reindex(idx)` — one entry per calendar month in the span. The Timestamp index `idx.to_timestamp()` is used for the model.
- **`isna() -> None`:** Any `NaT`/missing month produces `None` for all three outputs. A gap in an otherwise 6+ month history must **not** be filled with zeros or forward-filled values (see `test_forecast_falls_back_when_a_month_is_missing`).
- **Sum <= 0 -> None:** Prevents fitting on empty/zero-only histories.
- **Raw forecast `finite && >= 0`:** `math.isfinite` + non-negative check before accepting. Negative or non-finite fits are discarded.
- **2-SD band:** `sd = model.resid.std()`. Lower = `max(fc - 2*sd, 0)`, Upper = `fc + 2*sd`. An 80%–95% style interval (no explicit `alpha` — pure residual dispersion).
- **Model:** `trend="add"`, `initialization_method="estimated"`, single-step `forecast(1)`. No seasonal component — spending seasonality is handled by the caller (period-average vs ML toggle).

### 2.3 `forecast_next_month(expenses_df, recurring_templates=None) -> dict`

```python
{
  "total":           float | None,   # point forecast
  "lower":           float | None,   # lower band
  "upper":           float | None,   # upper band
  "by_category":     dict[str, float],  # cat -> rounded fc (only when cat_fc is not None)
  "fallback":        bool,           # True when total is None — caller must use period-average
  "history_months":  int,            # _elapsed_months(_monthly_totals(df))
  "selected_model":  str,            # last_month | mean_3 | mean_6 | ewma | ets | hybrid
  "model_metrics":   dict,           # per model: mae, smape, bias
  "backtest_origins": int,
  "selection_reason": str,
}
```

- `_ets_forecast(df)` is the history gate: when it returns `None`, no other model is used, so `total` is `None` and `fallback=True`.
- `backtest_forecasts(monthly_values, recurring_templates)` chooses the model for the total with a rolling-origin backtest. A candidate must beat the MAE of `last_month` by at least 5%; with fewer than 3 origins `last_month` stays. `hybrid` (fixed bills + EWMA of the rest) runs only when `recurring_templates` is given.
- Band: ETS uses its 2-SD band. Another model uses `max(1.28 * MAE, 10% of total)` when there are at least 3 origins, else ±20%.
- A non-finite total falls back to the ETS values, then to `None`.
- **Per-category loop:** for each `category` in `dropna().unique()`, slices `df[category == cat]`, runs `_ets_forecast(sub)` independently. Entry added only when `cat_fc is not None`, rounded to 2 decimals. Categories with insufficient history are silently omitted.
- **Caller contract (`app_pages/forecast.py`):** When `fallback` is `True` or `total is None`, the page shows a caption *"Not enough history (needs 6+ months)"* and falls back to `daily_avg * days_in_period` (burn-rate projection). When `fallback` is `False`, it shows the selected model, `80% range: lower – upper` and `history_months` in the caption, and the backtest metrics in the "Model accuracy" expander.

---

## 3. Anomaly Detection — IsolationForest

### 3.1 Signature

```python
def detect_anomalies(expenses_df: pd.DataFrame, contamination: float = 0.05) -> pd.DataFrame
```

### 3.2 Feature engineering

The `category` code is not a feature any more. The matrix has these columns (`feature_cols`):

| Feature | Derivation |
|---------|-----------|
| `amount_eur`, `log_amount` | raw amount, and `log1p` of the amount (clipped at 0) |
| `amount_vs_user_median`, `amount_vs_cat_median`, `amount_vs_merch_median` | amount divided by the median of the user, the category and the merchant |
| `merchant_count`, `merchant_age_days`, `is_new_merchant`, `days_since_same_merchant` | history of the merchant (key from `domain.merchant.normalize_merchant`); 999 days when there is no earlier charge |
| `dow`, `month`, `dom` | weekday (0=Mon), month, day of month |
| `recurring_prob` | 0.1 to 0.9, from the mean gap between charges of the merchant |

`NaN` and infinite values become 0. The matrix is then standardized with `StandardScaler`; if that fails, the raw matrix is used.

### 3.3 Model & output

```python
model  = IsolationForest(contamination=contamination, random_state=42)
labels = model.fit_predict(X)          # -1 = anomaly
scores = model.decision_function(X)    # stored as anomaly_score (lower = more anomalous)
flagged = df[labels == -1].sort_values("anomaly_score")
```

Enrichment on flagged rows:

```python
flagged["multiplier"] = amount / cat_median  # rounded to 1 decimal; None when median is 0/falsy
flagged["severity"]   # high | medium | low, by tertile of anomaly_score among the flagged rows
flagged["reasons"]    # list of short texts: category, merchant and user multiples, new merchant, MAD and IQR outliers
```

- Default `contamination=0.05` — ~5% flagged. Caller (`insights.py`) uses the default.
- Deterministic via `random_state=42`.
- Returned DataFrame is sorted by `anomaly_score` ascending (most anomalous first). Insights page re-sorts by `date desc` for display.
- `structured_anomalies(df)` returns the same scan as `ExpenseAnomaly` records (`transaction_id`, `score`, `severity`, `reasons`).
- `MIN_ROWS_FOR_ANOMALIES` gate: `len(df) < 20` -> empty frame. Mirrors the stated 20-row minimum.

---

## 4. Subscription / Recurring Detection

```python
def detect_subscriptions(expenses_df, min_months: int = 3) -> DataFrame
```

| Step | Detail |
|------|--------|
| Guard | `None`/empty or no `description` column -> empty frame |
| Key | `normalize_merchant(description)`; if that is empty, the stripped lower-case description. Rows without a key are dropped. The amount is **not** part of the key, so a price change stays in the same group |
| Group gate | `len(grp) < min_months` skip |
| Cadence | Each gap in days falls in a bucket of `_CADENCE_RANGES`: weekly 5–9, monthly 25–35, quarterly 80–100, annual 340–390. One bucket must hold at least 60% of the gaps, or the average gap must fall in a bucket that has at least one gap |
| Regularity | The largest gap must not exceed `_CADENCE_MAX_GAP` (weekly 15, monthly 60, quarterly 120, annual 500). The average gap must be in the range of the bucket, unless 80% of the gaps are |
| Price change (NJO-128) | `_price_changes` finds the changes in the last 12 charges with a date and an amount above 0, in their own currency (in euros when they have more than one). `u` is the usual step between two charges (median, without the tested step). A step above `max(1% of the old price, 5u)` counts when the old and the new price also differ by more than that, the latest charge is still on that side of the old price, and it is not one odd charge. The docstring defines the old and the new price. A fixed price has `u = 0`, so one charge is enough; a bill that varies (`u` above 1%) needs 6 charges, 3 of them before the change. The newest change gives `old_median` and `new_median`. The newest rise of 10% or more sets `price_change_narrative`, also when a smaller change came after it |
| Output columns | `description` (most frequent original text), `merchant_key`, `category`, `amount_eur` (the price now in euros, `new_median` at the rate of the last charge), `old_median` and `new_median` (in `price_currency`, equal without a change), `price_currency`, `price_changed_on` (first charge with the new price, missing without a change), `months_seen` (number of charges), `avg_gap_days` (1 dec), `cadence`, `amount_change_pct`, `price_change_narrative`, `last_date` |
| Sort | `last_date desc` |

---

## 5. Learned Categorizer — TF-IDF + LogisticRegression

### 5.1 Model classes

| Class | Training data | Gate | Vectorizer | Classifier |
|-------|--------------|------|------------|------------|
| `_CategorizerModel` | `description, category, subcategory` (dropna on desc+cat) | `len < 10` or `nunique(cat) < 2` -> fail | `FeatureUnion` of word TF-IDF `(1,2)` and `char_wb` TF-IDF `(3,5)` | `LogisticRegression(max_iter=500, class_weight="balanced")`; `CalibratedClassifierCV(cv=3)` with 50+ rows and 3+ categories |
| `_SubcategorizerModel` | Per-category rows with non-empty `subcategory` | `len < 8` or `nunique(subcat) < 2` -> fail | same | `LogisticRegression(max_iter=500)`, not balanced; calibrated with 50+ rows |

- `_CategorizerModel.train` also trains one `_SubcategorizerModel` per `category` on its non-empty subcategory rows.
- Texts are lower-cased and get the normalized merchant name in front (`_prepare_texts`).
- `predict(text) -> (label, confidence)` via `predict_proba().max()`.
- Sub-model parent keeps `sub_models: dict[category, _SubcategorizerModel]`.

### 5.2 Caching & fingerprinting

```python
CATEGORIZER_MODEL_VERSION = 4   # bump invalidates all caches
CATEGORY_CONFIDENCE    = 0.5
SUBCATEGORY_CONFIDENCE = 0.4
```

```python
@st.cache_resource(max_entries=8)
def get_categorizer(user_id, model_version, fingerprint) -> _CategorizerModel: ...
```

- Cache keys on `(user_id, model_version, fingerprint)` — never leaks across users.
- **Fingerprint:** `len(df) + "|" + md5(sorted((desc|cat|subcat).lower().strip()))`. Any addition, deletion, or correction (category or subcategory edit) changes the fingerprint and forces a fresh model. `subcategory` missing -> filled with `""`.
- `clear_categorizers()` calls `get_categorizer.clear()` (e.g. on account deletion).

**Registry gate:** with a `user_id`, `_active_categorizer` only reads (NJO-142): it predicts from the version that the user activated, trained once per app start from the rows stored with it (`ml_models.training_rows`). `train_candidate` trains and registers a candidate (`ml/registry.py`, table `ml_models`) when the expenses changed. Only `services/daily_jobs.py` calls it, a minute after the app starts and then every hour, because it takes seconds. It makes no candidate for expenses whose version the user discarded: the audit entry of the discard holds the fingerprint (`db.is_ml_dataset_discarded`, NJO-162). The keyword map answers when no version is active, when the active version did not pass its test on the newest 20 % of the expenses (`categorizer_doubt`, NJO-141), or when an active version has no stored rows and the expenses changed. The user activates models in Settings (Streamlit: ML tab; desktop: `server/desktop/ml.py`). Without a `user_id` the trained model answers directly.

### 5.3 Suggestion pipeline

```python
suggest_category(df, text, min_confidence=0.5, user_id) -> (cat|None, conf)
# with a user_id: the active version; without: trained on demand
```

```python
suggest_category_and_subcategory(df, text, min_confidence=0.5, min_sub_confidence=0.4, user_id)
  -> (category, subcategory, cat_conf, sub_conf)
```

Rules:
1. `categorize_expense(text)` (keyword map from `bank_import`) is always computed as `kw_cat, kw_sub`.
2. If there is no active model (see the registry gate) or `model.clf is None` -> return `(kw_cat, kw_sub, 0, 0)`.
3. `cat, cat_conf = model.predict(text)`. If `cat_conf < max(min_confidence, auto_threshold)` (the threshold stored with the active model) -> return `(kw_cat, kw_sub, 0, 0)` (keyword wins both fields).
4. Otherwise look up `sm = model.sub_models.get(cat)`. If it exists, `s, sc = sm.predict(text)` and keep it only when `sc >= min_sub_confidence`.
5. Fallback refinement: if no confident subcategory but `kw_cat == cat` and `kw_sub` exists, borrow `kw_sub` with `sub_conf = 0.0`.

`pick_manual_suggestion(df, text, user_id)` wraps this for the manual expense form and adds `source` (`classifier` or `keywords`). `ml_status_line(...)` gives the one-line model state.

---

## 6. Clustering & Budget Recommender

### 6.1 `cluster_month_patterns(df, n_clusters=3) -> dict`
- Pivots `ym x category` sums (`fillna(0)`). Gate: `len(pivot) < 6` -> `{"ok": False, "reason": "short_history"}`.
- `StandardScaler().fit_transform(pivot.values)` then `KMeans(n_clusters=min(n_clusters, len(pivot)), random_state=42, n_init=10)`.
- Current month = `pivot.index[-1]`, its label = `labels[-1]`.
- Dominant categories: `profile = pivot[labels==current_label].mean(axis=0)`, `overall = pivot.mean(axis=0)`, `diff = profile - overall`, top 3 positive diffs.
- Returns `{ok, month, label, n_months_in_cluster, dominant_categories, avg_total}`.

### 6.2 `suggest_budgets(df, months=6) -> dict[category, float]`
- Pivots last `months` months (`tail(months)`).
- Per category: skip if `len(series) < 3 or sum <= 0`. Otherwise `mean + slope` where `slope = np.polyfit(arange(len), values, 1)[0]` (one step ahead linear trend), `max(...,0)` rounded 2 decimals.

---

## 7. Degradation & Fallback Table

| Condition | Forecast | Anomalies | Categorizer | Clustering | Subscriptions |
|-----------|----------|-----------|-------------|------------|---------------|
| `< 6 elapsed months` | `fallback=True`, `total=None` -> caller uses period-average | — | — | `ok=False, reason="short_history"` | — |
| `< 20 rows` | — | empty `DataFrame` | — | — | — |
| `< 10 rows` or `< 2 categories` | — | — | `train()` returns `False`; `predict` returns `None,0`; callers fall back to keyword map | — | — |
| Missing `statsmodels` | `(None,None,None)` via broad `except` | — | — | — | — |
| Missing `sklearn` | — | empty frame | `False` / `None,0` | `ok=False, reason="no_sklearn"` | — |
| `llama_cpp` missing (LLM, not forecasting, but same pattern) | — | — | — | — | — |
| Any other exception during fit/predict | `(None,None,None)` / empty frame / `False` | | — | Every public helper catches `Exception` and returns a safe sentinel (dict with fallback, empty frame, or `False`). Pages never crash. |

In `app_pages/forecast.py`:
- `method == "ML model"` computed block always checks `ml_result["fallback"] or ml_result["total"] is None` and shows the period-average projection + explanatory caption instead.
- `method == "7-day average"` with empty recent window also falls back to period average (avoids 0 projection).

---

## 8. Optional Intelligence Input — `market_data.py`

Treated as intelligence input, not a forecast driver. Refresh is **optional, key-less, and non-blocking**:

- Primary: `query1.finance.yahoo.com/v8/finance/chart/{sym}` (`regularMarketPrice` or last non-null `close`). Fallback: `stooq.com/q/l/?s={sym}&f=sd2t2ohlcv&h&e=csv` (`Close` CSV).
- `PRICES_MAX_AGE_DAYS = 1`. `prices_are_stale(df)` returns `True` when any `last_price_date` is `None/NaT` or `days >= 1` (UTC-aware comparison).
- `@st.cache_data(ttl=1800)` caches even failures (`None`) for 30 min. Background thread via `maybe_refresh_in_background` uses a process-wide `_refresh_lock` and a daemon `Thread` that calls `refresh_prices_if_due(..., cached=False)` and `bump_data_revision` on success.
- No intelligence feature depends on market prices being fresh — stale prices keep the previous value.

---

## 9. Page Integration — `app_pages/forecast.py`

```
q.income(user_id) -> salary-cycle detection (compute_salary_cycle, SALARY_DAY=10)
q.expenses(user_id), q.budgets(user_id) -> period slice [period_start, period_end]
Method toggle: "Period average" | "7-day average" | "ML model"
  Period average: period_average_projection: total_spent / days_elapsed
  7-day:          seven_day_projection: sum(recent_7d) / min(days_elapsed,7)  (fallback to period if recent empty)
  ML model:       forecast_next_month(dfe, q.recurring(user_id))  (fallback to period if fallback)
  projected = daily_avg * days_in_period   (except ML path where projected = ml total directly)
```

Displays a KPI band (`ui.panel.page_kpi_band`: spent, daily average, projected, budget, each with the amount in another currency), a naive ±15% band for the two non-ML methods, a budget progress bar, a pacing line, the overspend target `target_per_day = (budget - spent)/days_remaining`, the fixed/discretionary split and the savings scenarios.

Per-category table rendered only when `ml_result and not fallback and by_category`.

**Desktop app:** the forecast is part of the Insights page (`desktop_ui/src/app/InsightsForecast.tsx`), which reads `GET /api/web/v1/insights/cycle` (`server/desktop/insights.py`, calculation in `services/finance_queries.py`). Budget suggestions are at `GET /api/web/v1/plan/budgets/suggestions` (`server/desktop/plan.py`).

---

## 10. Optional-Dependency Guards

Every `sklearn` / `statsmodels` / `llama_cpp` import is **lazy inside the function** and caught as `Exception` (not just `ImportError`):

```python
try:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
except Exception:
    return None, None, None
```

```python
try:
    from sklearn.ensemble import IsolationForest
except Exception:
    return pd.DataFrame()
```

On Windows, missing Vulkan/MSVC DLLs raise `OSError` on import — the `Exception` catch prevents a page crash and surfaces a diagnostic (LLM) or silent fallback (forecasting).

---

## 11. Test Coverage Map

| Test file | Key cases |
|-----------|-----------|
| `tests/test_forecasting.py` | `test_forecast_falls_back_with_short_history` (<6 Months) ; `test_forecast_with_enough_history` (band ordering, history_months==12); `test_forecast_history_months_are_elapsed_not_row_count` (6 rows over 36 months -> fallback); `test_forecast_falls_back_when_a_month_is_missing` (March gap -> None); `test_anomalies_flags_outlier` (huge row flagged); `test_anomalies_returns_empty_for_small_data` (<20 rows); categorizer train/predict, cluster, subscriptions, budgets |
| `tests/test_forecast.py` | `compute_salary_cycle` salary-day clamping (Feb 28/29, month-end 31->30) and latest-salary override |
| `tests/test_forecast_scenarios.py` | projection band, breakdown and savings scenario |
| `tests/test_insights.py` | `month_over_month`, `unusual_expenses`, `days_until_budget_depleted`, `savings_projection` (NaN guards, withdrawal) |

New code must add/extend tests when changing: reindex logic, gap handling, feature list, contamination, or the fallback dict shape.

---

## 12. Agent Checklist

- [ ] Did you keep `_elapsed_months` as calendar-span, not row count?
- [ ] Does any new month handling reindex with `period_range` and treat `isna()` as `None`? (No interpolation.)
- [ ] Is the ETS `trend="add"` / `initialization_method="estimated"` unchanged without a test update?
- [ ] Are `lower/upper` clamped (`max(lower,0)`) and is `raw_fc` checked for `finite && >=0`?
- [ ] Does `feature_cols` in the anomaly scan still hold its 13 features, without a numeric category code? (The category enters through `amount_vs_cat_median`.) Update this file and the tests when you change the list.
- [ ] Is `contamination` left at `0.05` unless the caller explicitly overrides?
- [ ] Are all new `sklearn`/`statsmodels` imports inside `try/except Exception`?
- [ ] Does `forecast_next_month` still return all ten keys: `total, lower, upper, by_category, fallback, history_months, selected_model, model_metrics, backtest_origins, selection_reason`? The legacy Forecast page and the desktop Insights route read them, so do not remove or rename one.
- [ ] Are categorizer `model_version` / `fingerprint` changes reflected in the cache key?

---

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
