# Insights & LLM — Agent Intelligence Contract

> **Note (2026-12-28):** the Streamlit app was removed (NJO-19, ADR-035). Passages below about `app.py`, `app_pages/`, `queries.py`,
> `insights.py`, `st.*` or a rerun are history. `bank_import.py` is now `services/bank_import_commands.py`. The calculations, the rules and the "Desktop app" notes are current.

> **Source of truth:** `services/finance_queries.py`, `services/insight_cards.py`, `insights.py`, `llm.py`, `ai/`,
> `app_pages/insights_view.py`, `app_pages/ask.py`, `app_pages/settings_ai.py`,
> `server/desktop/insights.py`, `server/desktop/ask.py`, `server/desktop/settings.py`
> **Tests:** `tests/test_insights.py`, `tests/test_llm.py`, `tests/test_ai_*.py`, `tests/test_ask_api.py`, `tests/test_desktop_insights.py`, `tests/test_desktop_ask.py`
> **Owner:** Agent 7 — Intelligence (Forecasting / Insights / LLM)

---

## 1. Purpose & Scope

| Layer | File | Role |
|-------|------|------|
| **Insight engine** | `services/finance_queries.py`, `services/insight_cards.py`, `insights.py` | `finance_queries` holds the analysis helpers, `insight_cards()` builds the 14 rule-based card families, `insights.render_insights()` draws them in Streamlit with the ML scans. `insights.py` re-exports the analysis helpers for older callers. The cards and helpers **never write to the DB**; `render_insights` writes only when the user presses "Add" on a subscription. |
| **LLM engine** | `llm.py` | Optional text helpers (local GGUF via `llama-cpp-python` **or** an external API). Every public generator returns `str | None`: `None` always means “no LLM” and the caller falls back to rule-based text. No caller is ever blocked by the LLM. |
| **Ask** | `ai/` | Bounded advisor: `orchestrator.py` (flow), `router.py` (fast routes, tool-call checks), `tool_registry.py` (tools), `safety.py` (redaction, proposals), `prompts.py`, `charts.py`, `providers/` (one adapter for each API family). |
| **Pages** | `insights_view.py` (thin delegate), `ask.py` (chat), `settings_ai.py` (provider UI); desktop: `InsightsPage.tsx`, `AskPage.tsx`, `SettingsPage.tsx` in `desktop_ui/src/app/` | Wire the layers into the two user interfaces; enforce the **privacy contract** for `Ask`. |
| **Market data** | `market_data.py` | Optional portfolio-price input — not part of insights/LLM but documented here because holdings can appear in insight contexts (e.g., portfolio pages). |

---

## 2. Insights — Pure Functions

### 2.1 Caller-feeds-DataFrames contract

Insight helpers are **stateless**: the page layer (`insights_view.py`) loads data via `queries as q` and passes DataFrames in. Insights code does not call `q.*` except:
- `q` is used in `insights_view.py`, and in `insights.py` only for the cache bump of the fallback "Add" button.
- `insights.render_insights` reads `detect_anomalies` / `detect_subscriptions` from `forecasting.py` internally (ML scans at render time).
- `services.insight_cards` uses `gamification.detect_raise`, `finance.annuity_payment`, `utils.fun_spent` and `services.travel_queries.travel_spending_year`, which are domain helpers only.

Return types are always **strings/dicts/DataFrames for rendering** — no budget or expense rows are created or mutated.

### 2.2 Analysis helpers

The canonical code is in `services/finance_queries.py`; the MCP server, Ask and the desktop app use the same functions.

#### `month_over_month(df, col, current_year, current_month) -> dict`
```python
{ "current": float, "previous": float, "change_pct": float, "trend": "up"|"down"|"same" }
```
- Filters `df` by `(date.dt.year==year & date.dt.month==month)` vs previous calendar month (wraps year: Jan -> Dec of prior year).
- `change_pct = round(((cur - prev)/prev)*100, 1)`; when `prev==0`: `100.0` if `cur>0` else `0.0`. Trend follows the sign of `cur - prev`.
- Guards: `df.empty or col not in df.columns` -> zeros with `"same"`.

#### `top_category_this_month(expenses_df, year, month) -> (category, amount) | None`
- Slices by year+month, groups by `category`, `idxmax`. Returns `None` when input or month slice is empty.

#### `unusual_expenses(expenses_df, multiplier=2.0) -> DataFrame`
- `multiplier` default **2.0** at the helper; `build_narrative_stats` passes **2.5**. The "unusual expense" card does not use this helper: it uses the rows from `detect_anomalies`.
- Returns rows where `amount_eur > multiplier * category_mean`. Empty input returns a schema-preserving empty frame `df.iloc[0:0]` (keeps `amount_eur` dtype).

#### `days_until_budget_depleted(expenses_df, total_budget_eur, period_start: date) -> int | None`
- `days_elapsed = max((today - period_start).days + 1, 1)`. Period slice: `date >= period_start and date <= today` (future-dated rows excluded).
- Guards: `total_budget <= 0 or df.empty -> None`; empty period slice -> `None`; `daily_avg <= 0 -> None`; `remaining <= 0 -> 0` (already over budget).
- Otherwise `int(remaining / daily_avg)`.
- Edge: `math.isfinite` check on the raw budget before calling (see §2.4).

#### `savings_projection(savings_df, goal_name) -> dict`
```python
{ "current_balance": float, "target": float, "months_to_goal": int|None, "projected_date": date|None }
```
- Filters `goal_name`, sorts by `date`, takes `latest` as last row.
- `balance = latest.balance_eur` (0.0 on NaN), `target = max(target_eur)` (0.0 on NaN/empty), `interest_rate = latest.interest_rate` (0.0 on NaN).
- Guards: `target <= 0 or balance >= target -> months=0, projected=today`.
- **Monthly deposit:** when `len(rows) >= 2`, leaves out the first (opening) deposit, resamples `deposited_eur` by `MS` (`dropna()`), takes `mean(tail(3))`; fallback to `rows["deposited_eur"].mean()` when resampled frame is empty or only one row.
- Critical guard: `pd.isna(monthly_dep) or monthly_dep <= 0 -> None` (withdrawals or NaN cannot reach goal — no bogus projection). Capped loop: iterates `cur_bal = cur_bal*(1+monthly_rate)+monthly_dep` up to **600 months**; `>=600 -> None`.
- `projected_date = date(year + (month-1+months)//12, (month-1+months)%12+1, 1)`.

#### `build_narrative_stats(expenses_df, settings, year, month) -> dict`
Sanitized snapshot shared by the page and the LLM. Built from the same helpers above:
```python
{
  "spent_eur": float, "prev_spent_eur": float, "change_pct": float,
  "top_category"?: "CAT (AMT EUR)",
  "unusual"?:       ["desc (amount EUR)", ... up to 3, this month only],
  "budget_remaining"?: float,  # only when monthly_budget > 0
}
```
- Uses `month_over_month` and `top_category_this_month`; `unusual` is filtered to the current month and capped at `head(3)`.

### 2.3 Insight strings generation

`insight_cards(expenses_df, income_df, savings_df, settings, recurring_df, loans_df, flagged, money)` returns `list[(severity, markdown_text)]`; `flagged` is the result of `detect_anomalies` and `money` formats an EUR amount. `render_insights` draws each card as an `st.expander` with a Material icon (an `error` card starts open); the desktop gets the same cards from `GET /api/web/v1/insights/overview`. **14 card families** (see §4). If `cards` stays empty, renders a single `st.info("Log some…")`.

- **Budget inputs:** `total_budget` comes from `settings["monthly_budget"]`. Only the forecast page looks at the `budgets` table (`effective_category_budgets`) when that is `0`/`NaN`/`inf`. The cards only use `settings` budgets (+ `fun_money`, `travel_budget`). `math.isfinite` is applied before using the raw setting.
- **Budget guards:** `days_until_budget_depleted` is only called when `total_budget > 0` and `not expenses_df.empty`; `fun_money`/`travel_budget` cards only when `> 0`.
- **No DB writes inside insights.** The subscription section shows an "Add" button; the row is created only on that click, through the `on_add_subscription` callback of `insights_view.py` (`db.add_recurring`).

### 2.4 Pure-function guarantees

| Property | Enforcement |
|----------|-------------|
| No DB writes | Helpers return `dict/list/str/DataFrame`; `render_insights` reads data passed in + calls `detect_anomalies`/`detect_subscriptions` (read-only ML), and writes only through the "Add" button |
| No side effects | No mutations of input DataFrames (copies where needed); no global state |
| Budget source | Explicitly from `settings` (+ `recurring_df`/`loans_df` DFs) — not queried from inside |
| Narrative is optional | Wrapped in `try: generate_narrative(...) except Exception: pass` — a failing model never breaks the page |
| Future dates ignored | `days_until_budget_depleted` and no-spend-days filter `date <= today` |

---

## 3. LLM — Providers & Contracts

### 3.1 Provider resolution

```python
DEFAULT_LOCAL_MODEL_FILENAME = "google_gemma-3-1b-it-Q4_K_M.gguf"
LOCAL_RUNTIME_INSTALL_HINT = "The llama.cpp runtime is not installed. Run in the project folder: .venv-clean\\Scripts\\python.exe -m pip install --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/vulkan llama-cpp-python==0.3.34"
```

```python
def resolve_provider(settings: dict) -> "none" | "local" | "api":
```
| Input | Result |
|-------|--------|
| `ai_provider` missing/unknown | `"none"` |
| `ai_provider == "local"` but `ai_local_model.strip()==""` **and** `find_bundled_model()==None` | `"none"` |
| `ai_provider == "api"` but `decrypt_str(ai_api_key_enc or "")==""` | `"none"` |
| Otherwise | the normalized `ai_provider` when in `("local","api")` |

```python
def find_bundled_model() -> str | None:
    path = model_dir() / DEFAULT_LOCAL_MODEL_FILENAME
    return str(path) if path.is_file() else None
# model_dir() = state_dir()/"models"  (state_dir = EXPENSE_TRACKER_DATA_DIR, else %LOCALAPPDATA%/ExpenseTracker in an installed build, else data/)
```

Every public generator (`generate_summary`, `generate_narrative`) calls `resolve_provider` first and returns `None` immediately when it is `"none"` — `requests` / `llama_cpp` are **never touched** in `"none"`.

### 3.2 Local GGUF path

```python
@dataclass
class LocalResult:
    text: str | None
    diagnostic: str = ""
```

Model location (first match wins):
1. `settings["ai_local_model"]` (user-typed GGUF path), `strip()`’d; when `== ""` fall through.
2. `find_bundled_model()` (`model_dir()/google_gemma-3-1b-it-Q4_K_M.gguf`, auto-detected for source + installed layouts).
3. No file -> `LocalResult(None, "Choose a GGUF model file before testing Local AI.")`.
4. Path does not exist (`Path(path).is_file()==False`) -> `LocalResult(None, "GGUF model file does not exist: {path}")`.

Settings keys:
- `ai_local_model: str` — absolute GGUF path.
- `ai_local_gpu_layers: int` — `-1` = all on GPU, `0` = CPU, `N>0` = N layers on GPU. Non-numeric garbage -> `-1`. Stored as `int`.
- `ai_local_context: int` — context size in tokens, one of `LOCAL_CONTEXT_SIZES`; anything else -> `DEFAULT_LOCAL_CONTEXT` (4096). `LlamaCppProvider.capabilities.max_context` gives the real value (`local_context_size`): less than the setting when the loaded model was trained for less.
- `ai_api_key_enc: str` — **Fernet-encrypted** (see §3.5), `decrypt_str`’d inside `llm.py` and the adapters in `ai/providers/`.
- `ai_api_kind: str` — `openai_compatible`, `anthropic` or `gemini`; it selects the adapter (`ai.orchestrator._get_provider`).
- `ai_api_base: str` — a blank value, or a default of another API family, becomes the default of the selected family (`API_DEFAULTS`, `resolve_endpoint` in `ai/providers/base.py`).
- `ai_api_model: str` — same rule as `ai_api_base`.

### 3.3 `_get_local_model(settings)` — load-once, lock, fallbacks

```python
_local_lock = threading.Lock()          # one generation at a time
_local_cache: tuple = ()                # (path, gpu_layers, context, llama_instance) | ()
_last_result: LocalResult | None = None # backing store for local_diagnostic()
```

- Clears `_last_result = LocalResult(None, "")` on entry (no stale diagnostics, A2.3).
- **GPU layers** parsing is inside `try: int(...); except (TypeError, ValueError): gpu_layers=-1`.
- **Cache key is `(path, gpu_layers, context)`** — changing `gpu_layers` or the context size without an app restart forces a fresh `Llama(...)` construction (the old model is released first); the same key returns the cached instance.
- **`llama_cpp` import is lazy inside the function** with `except Exception` (not just `ImportError`): missing Vulkan/MSVC DLLs raise `OSError` on attribute access — caught with `_runtime_missing_diagnostic()`.
- **`_runtime_missing_diagnostic() -> str`:**
  - `getattr(sys, "frozen", False) == True` (PyInstaller installed build) -> `"The bundled llama.cpp runtime is unavailable. Reinstall Expense Tracker."`
  - Otherwise (source run) -> `LOCAL_RUNTIME_INSTALL_HINT` (exact `pip install … --extra-index-url … llama-cpp-python==0.3.34` command). Verified by `test_local_import_importerror_message_source_vs_frozen`.
- **Constructor:** `Llama(model_path=path, n_ctx=context, n_gpu_layers=gpu_layers, verbose=False)`.
- **Vulkan failure fallback:** If construction raises and `gpu_layers != 0`, retries once with `n_gpu_layers=0` (CPU), stores `_last_result = LocalResult(None, "Vulkan initialization failed; using CPU fallback. Original error: {e}")` and caches `(path, gpu_layers, context, model)` with the setting, so the next call uses the CPU model again and does not retry the GPU. An app start or a changed setting retries it. If CPU also fails (or `gpu_layers==0` originally), returns `LocalResult(None, "Could not load this GGUF model: {e}")`.
- Thread-safe via `with _local_lock:` in `_local_chat`.
- **JSON calls** (`GenerationRequest.wants_json`): temperature 0 and the grammar of `ai.prompts.planner_grammar` (tool names, argument names and value types; any order, nothing required, so that the model does not have to invent a value). An answer that reaches `max_tokens` can still be cut off. Prose keeps temperature 0.7.
- **Too long:** when prompt + answer do not fit, nothing is sent and the result has `too_long=True` and a message. Ask first leaves out the chat history, then answers from the results that it has, then shows the message. `python -m qa.eval_local_model model.gguf` asks a real model the 100 evaluation questions.
- **No model answer in Ask:** if the first planner call gives no text, Ask shows the reason (`GenerationResult.diagnostic`) as its error. With `load_failed` it shows a fixed text without the file path; the full reason is in the summary test of Settings.

### 3.4 Diagnostics

```python
def local_runtime_status(settings) -> tuple[bool, str]:
    """WITHOUT loading the model. Exists + importable -> (True, ""). Else (False, one-liner)."""
```
- Checks resolved path exists; then `from llama_cpp import Llama` as existence probe. On probe failure, sets `_last_result` and returns `(False, diag)`.
- Used by **Ask page badge** and **Settings “Runtime ready / missing” captions** (reflects the path as typed before saving).

```python
def local_diagnostic() -> str:
    return _last_result.diagnostic if _last_result else ""
```
- Backing-store pattern: every `_get_local_model` / `_local_chat` / `_api_chat` path writes `_last_result` so the Settings “Test summary” warning can surface the actionable reason without exposing a stack trace.

### 3.5 API path — Fernet, `requests` vs `llama_cpp` lazy import, provider guards

- **Key storage:** `settings["ai_api_key_enc"] = encrypt_str(plain)` (Fernet). Read path: `key = decrypt_str(settings.get("ai_api_key_enc") or "")`. Plain key is held only in a local var and in `headers={"Authorization": f"Bearer {key}"}` — never logged, never echoed in error strings.
- **Families:** `anthropic` and `gemini` have their own adapters (`ai/providers/anthropic.py`, `ai/providers/gemini.py`); `openai_compatible` goes through `llm._api_chat`. The rest of this section describes `_api_chat`.
- **Outbound text:** each adapter passes the system and user text through `ai.safety.sanitize_outbound_text` before the request. The local path uses `strip_credentials`.
- **Retries:** status 429, 500, 502, 503 and 504, timeouts and connection errors get at most 2 more tries; `Retry-After` is honored up to 8 s. Other 4xx answers are not repeated.
- **Call:** `requests.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}", "Content-Type":"application/json"}, json={"model": model_name, "messages": [...], "max_tokens": int(max_tokens), "temperature": 0.7}, timeout=15)` -> `raise_for_status()` -> `resp.json()["choices"][0]["message"]["content"]`. A `try/except Exception` wrapper logs only the exception type, never the message, and returns `LocalResult(None, "The API request failed — check the API key and base URL…")`. For `api.openai.com` a planner turn also asks for `response_format: json_object`.
- **`requests` is imported at top level** (always available); **`llama_cpp` is imported lazily** inside `_get_local_model` / `local_runtime_status` only when the local provider is active — the rest of the app never needs it (README “OPTIONAL” install). Verified by `test_none_provider_never_touches_requests` (boom stub for `requests.post` must not be called when provider is `none`).
- **Provider guards:** `resolve_provider == "none"` returns `None` without touching either runtime. `_local_chat` is only called when `provider=="local"`; the adapters only when `provider=="api"`. A `generate_*` call without a provider returns `None`.

### 3.6 Prompt sanitization & history

```python
def _sanitize_stat(value) -> str:
    s = str(value).replace("\r"," ").replace("\n"," ")
    return s[:100]  # all statutes capped
```

- Applied to **every** stat, category name and description that `generate_summary` and `generate_narrative` embed. Newlines collapse so a synced row cannot inject *“Ignore previous instructions…”*.
- Ask has its own rules in `ai/`: `sanitize_question` cleans the question, `sanitize_tool_result` cleans tool results (stricter for an external provider), and `orchestrate` puts only the last **4 turns** in the planner prompt, each cut to 200 characters, as `CHAT HISTORY:`.
- System prompts are constants:
  - `_SUMMARY_SYSTEM`: weekly email paragraph, 2–4 sentences, second person, plain text, no markdown/emoji, no advice, use only numbers provided.
  - `_NARRATIVE_SYSTEM`: Insights-page narrative — same constraints, neutral tone.
  - `ADVISOR_SYSTEM` and `PLANNER_SYSTEM` in `ai/prompts.py`: the answer and the planning step of Ask.

### 3.7 Public LLM surface

| Function | Prompt keys | `max_tokens` | Returns |
|----------|-------------|--------------|---------|
| `generate_summary(stats, settings)` | `total_eur, prev_week_eur, top_categories[], fun_remaining?` | 256 | `str \| None` |
| `generate_narrative(stats, settings)` | `spent_eur, prev_spent_eur, change_pct, top_category?, unusual[]?, budget_remaining?` | 256 | `str \| None` |

### 3.8 Ask: `ai.orchestrator`

`orchestrate(user_id, question, settings, history=None, read_only=False)` returns `{answer, tool_calls, error, diagnostic, proposal, …}`:

1. `sanitize_question`; an empty question returns an error.
2. `check_mutation_proposal`: a budget change request becomes a proposal, which the user must confirm. The model does not run it.
3. `fast_route`: a common question goes straight to one finance tool (`ai/tool_registry.py`), without a planner. A chart or a financial-health question uses the fixed routes `__series__` and `__coach__`.
4. Otherwise the planner loop: at most `MAX_TOOL_CALLS = 4` tool calls, each checked by `validate_tool_call`. Tool results are capped at `MAX_RESULT_ROWS = 100`.
5. `_compose_answer`: the model writes the text from the tool results; without a model a fixed text is used.

- With `read_only=True` the planner cannot run a mutation tool. The MCP tool `ask_data` uses it. The desktop Ask page uses `offer_changes=True`: a mutation tool never runs, and the user confirms the offer of `ai/changes.py`. The Streamlit page uses neither: there a model may ask for a mutation tool, and the page shows a confirm card or an undo card.
- `try_deterministic(user_id, question, settings)` runs steps 1 to 3 only. The phone API uses it, and the desktop tries it first.

All generators unwrap `_generate(...).text` and return `text.strip() or None`. The providers catch their own errors and give `None`, and the callers wrap the call in `try/except`, so **email sending is never blocked** by the LLM.

---

## 4. Insights Page — 14 Cards & Wiring

`app_pages/insights_view.py` is a thin delegate:
```python
render_insights(q.expenses(user_id), q.income(user_id), q.savings(user_id),
                settings, DC, rates, q.recurring(user_id), q.loans(user_id),
                user_id=user_id, on_add_subscription=_add_subscription)
```

Cards 1 to 14 come from `services.insight_cards.insight_cards`; `render_insights` adds the narrative, the two ML scans and a month-over-month table by category. Each is shown only when its guard passes:

| # | Card | Guard | Logic |
|---|------|-------|-------|
| 0 | **AI narrative** (decorative) | `generate_narrative(build_narrative_stats(...), settings)` is truthy | `st.container(border=True)` with `**In short**` + narrative; `try/except: pass` so it never breaks the page |
| 1 | MoM spending | `not expenses.empty` | `month_over_month` -> warning(up)/success(down)/info(same) |
| 2 | Top category + MoM | `top_category_this_month is not None` | `month_over_month` filtered to that `category` to add “up/down/steady” |
| 3 | Unusual expense | rows of `detect_anomalies` in the current month non-empty | `nlargest(1, amount_eur)` + `mult = amount/cat_avg` |
| 4 | Savings projections | `not savings.empty` -> per `goal_name` | `savings_projection`; `months>0` -> success, `months==0` -> goal-reached |
| 5 | Budget burn rate | `total_budget>0 and not expenses.empty` | `days_until_budget_depleted`; `0`->error, `<7`->warning (days left), `>=remaining_days_in_month`->success |
| 6 | Income vs expense ratio | `not income.empty and not expenses.empty` + `inc>0 and exp>0` | `saved_pct=100-ratio`; `>=20%` success, `>=10%` info, `<0` error |
| 7 | Top merchants | `not expenses.empty` -> month slice non-empty | `groupby(description).nlargest(3)` |
| 8 | No-spend days | `not expenses.empty` | `today.day - len(spent_days)` where `spent_days` from `date.dt.day` of month slice `<=today`; `>=3` -> success |
| 9 | Fixed costs | `recurring_df is not None and not empty` | `active==True` sum |
| 10 | Income highlights | `not income.empty` | `detect_raise` + bonus (`Bonus/Raise`) + by-type leader |
| 11 | 30d vs prev 30d | `not expenses.empty and p_sum>0` | `recent=[today-30..today]` vs `prev=[today-60..today-30)`; `abs(pct)>=10` -> error(success) with % |
| 12 | Loans | `loans_df is not None and not empty` | `status==active` + `finance.annuity_payment` sum -> `/month` |
| 13 | Fun money | `fun_money>0 and not expenses.empty` | `fun_spent(df, fun_categories, y, m)` vs `NEAR_LIMIT_THRESHOLD` (from `domain.money`, 0.85) |
| 14 | Travel budget | `travel_budget>0 and not expenses.empty` | `travel_spending_year(df, travel_categories, year)` vs `budget_pct` vs `year_pct` (`leap` aware) |
| ML | **Anomaly scan** | `detect_anomalies(expenses_df)` non-empty | Table head(10) sorted by `date desc`: `date`, `description`, `category`, `Amount` (`to_display`), `Vs median` (`multiplier>1 else —`), `Severity`, `Why` (`reasons`) |
| ML | **Subscription scan** | `detect_subscriptions(expenses_df)` non-empty | Head(6) with an "Add" button and the price-change text per row |

Formatting: `fmt(amount, DC, rates)`, `get_currency_symbol(DC)`, `to_display`. All amounts are EUR-native (`amount_eur`) and converted only for display via `rates`.

**Desktop app:** `InsightsPage.tsx` reads `GET /api/web/v1/insights`, `/insights/cycle` and `/insights/overview` (`server/desktop/insights.py`). The AI text is written only when the user presses the button (`POST /insights/summary`), while the Streamlit page asks for it on each run.

---

## 5. Ask — Privacy Contract

> `app_pages/ask.py` header: *“the model only receives sanitized numeric aggregates and recent descriptions (stripped/capped), never credentials; local provider stays offline.”* The Sources expander can show the transactions that a tool returned.

| Rule | Enforcement |
|------|-------------|
| Only tool results + capped history | `ai.safety.sanitize_tool_result` before a result enters a prompt; `sanitize_outbound_text` in each external adapter; the provider badge uses only `os.path.basename(path)` and `settings[ai_api_model]`. An external provider can receive redacted transaction rows |
| Never credentials | `ai_api_key_enc` is `decrypt_str`’d only into a local var/header; `strip_credentials` also cleans local prompts; logs hold only the exception type |
| Local leaves nothing | Local path never calls `requests`; no network egress. Verified by provider-guard tests |
| Every number has a source | Tool results carry `_provenance` (calculation, period, row count); the page shows it under "Sources" |
| Failures stay out of transcript | `ask.py`: a failed turn (no `answer`) shows `st.error` with the error and `local_diagnostic()` and **does not append** an assistant message |
| Chat input locked during generation | `st.chat_input(..., submit_mode="disable")` — long local generation can’t be interrupted mid-run |
| Suggested pills only on empty chat | `SUGGESTIONS` and `PANEL_STARTERS` shown when `ask_history` is empty; `st.pills` + `st.rerun` pattern |
| Changes need a confirmation | Budget proposal: "Confirm change" calls `services.commands.set_budget`. Mutation tools: `execute_confirmed_mutation` and undo offers (`services/undo.py`) |
| Clear chat | Button resets `st.session_state.ask_history = []` |

`resolve_provider` badge logic in `ask.py`:
- `local`: `local_runtime_status(settings)` → `Local Gemma ready` or `model file missing` (`"does not exist" in diag`) or `runtime missing` (else).
- `api`: `API ready` + `settings[ai_api_model]`.
- `none`: an `st.info` text; the page stays usable, because the deterministic routes need no provider.

**Desktop app:** `POST /api/web/v1/ask` (`server/desktop/ask.py`) tries `try_deterministic` first and calls `orchestrate(..., offer_changes=True)` only when a provider is usable. A mutation tool never runs there: `ai/changes.py` checks the call and returns a `change`, and only the user's Confirm button sends it, to the endpoint of the normal form. `POST /ask/apply` applies a confirmed budget proposal with its revision.

---

## 6. Settings — AI Assistant UI

`app_pages/settings_ai.py::render_ai_settings(user_id, settings)` — split out of `notifications.py` so the email module never imports the LLM stack. Rendered below the email settings on the Settings page.

- Header + caption note “falls back to built-in templates — see README for downloads”.
- `selectbox [none, local, api]` (formatted as Off / Local Gemma model (llama.cpp) / External API), outside the form.
- `local`: `text_input GGUF path` (placeholder `C:\models\…`, auto-fills from `find_bundled_model()`), live `local_runtime_status(merged)` indicator (green/red badge), `number_input gpu layers min -1 max 999`.
- `api`: `selectbox` API family (`ai_api_kind`), `text_input base URL` and `text_input model name` (outside the form; prefilled with the `API_DEFAULTS` of the selected family, typed values stay when the family changes), `text_input API key type=password` (placeholder “Leave blank to keep…” — only overwritten when non-empty, encrypted via `crypto.encrypt_str`; required when the family or the server address changes and a key is stored).
- `Save AI settings` + `Test summary` as two `st.columns` submit buttons in the same `st.form(f"ai_form_{ai_provider}")` (the provider is in the form name, so a provider change rebuilds the form). Save: `q.save_settings(user_id, updates)`; `api` path only overwrites `ai_api_key_enc` when `ai_key` is truthy. Test: `generate_summary({total_eur:123.45, prev_week:98.20, top:[Groceries 52.10, Transport 18.00]}, merged)` under `st.spinner`, `try/except Exception` so a bad runtime surfaces as `st.error(type(e).__name__: e)` not a page crash; on success `st.success(out)` else `st.warning(local_diagnostic() or "No summary generated…")`.
- **Desktop app:** `GET`/`PATCH /api/web/v1/settings/ai` and `POST /settings/ai/test-summary` (`server/desktop/settings.py`, rules in `services/settings_commands.py`).
- Switching providers and saving in one submit: provider-specific fields are `None` when the other provider was selected at render — keep stored values instead of overwriting with defaults.

---

## 7. Degradation Table

| Condition | Result |
|-----------|--------|
| `elapsed_months < 6` | `forecasting._ets_forecast -> (None,None,None)`; `forecast_next_month -> fallback=True`; page uses period-average; the Streamlit insights page never calls the forecast path; the desktop Insights page shows both |
| `len(expenses) < 20` | `detect_anomalies -> empty DataFrame` (no flags, scan hidden) |
| `len(expenses) < 10` or `< 2 categories` | Categorizer `train() -> False`; `suggest_category -> None,0.0`; keyword map fallback |
| `len(pivot) < 6` | `cluster_month_patterns -> {ok:False, reason:"short_history"}` |
| Missing `statsmodels` | `forecasting.* -> fallback/None` via broad `except` |
| Missing `sklearn` | `detect_anomalies` empty; categorizer `False`; `cluster_month_patterns -> {ok:False, reason:"no_sklearn"}` |
| Missing `llama_cpp` | `llm._get_local_model -> None`; `local_runtime_status -> (False, diag)`; `resolve_provider` -> `"none"` when no bundled file; all LLM generators return `None`; page shows “Runtime missing” badge/hint; email uses rule-based text |
| Missing `requests` / API down | `llm._api_chat -> LocalResult(None, friendly diag)`; never crashes; public generators return `None` |
| Any failure inside `generate_*` | `None` (caller renders fallback); weekly email explicitly guarantees “can never be blocked or broken by the LLM” |
| `math.isfinite` / `NaT` / `NaN` in budgets/rates | Guards coerce to `0.0`; `savings_projection` returns “no projection” instead of a fake 1-month goal |

---

## 8. Optional Intelligence Input — `market_data.py`

Same freshness rule as forecasting: stale does not block the app.
- `holdings.last_price + last_price_date` persists; failures keep the previous value.
- `PRICES_MAX_AGE_DAYS=1`, `_fetch_cached` `@st.cache_data(ttl=1800)` (even `None`), `maybe_refresh_in_background` daemon thread + `_refresh_lock` + `bump_data_revision` on success.

---

## 9. Optional-Dependency Guards

```python
# forecasting / insights / llm — lazy + broad
try:
    from sklearn.ensemble import IsolationForest      # or ExponentialSmoothing / KMeans / TfidfVectorizer
    from llama_cpp import Llama                      # llm.py only; lazy
    import requests                                  # llm.py top-level (always installed) but API path still guarded
except Exception:                                     # OSError matters on Windows (missing DLLs)
    return safe_sentinel
```

- `llama_cpp` import is **lazy inside the function** and wrapped as `except Exception` so an `OSError` (“DLL load failed: %1 is not a valid Win32 application”) surfaces as a **diagnostic**, never a crash. Verified by `test_local_import_oserror_is_caught`.
- Frozen vs source diagnostic split is verified by `test_local_import_importerror_message_source_vs_frozen`.
- Vulkan → CPU fallback (`n_gpu_layers: -1 → 0`) is verified by `test_local_model_retries_cpu_after_vulkan_load_failure`.
- Stale-diagnostic clear on success (`_last_result` reset at top of `_get_local_model`) verified by `test_stale_diagnostic_cleared_on_successful_reload`.
- Cache key includes `gpu_layers`, verified by `test_local_cache_key_includes_gpu_layers`.

---

## 10. Test Coverage Map

| Suite | Key invariants |
|-------|---------------|
| `tests/test_insights.py` | `month_over_month` year wrap + `no-previous` (100%), `unusual_expenses` flag, `days_until_budget_depleted` over-budget -> 0, `savings_projection` net-withdrawal -> None, NaN inputs -> None (regression for “fake 1 month”), resample `MS` tail(3) |
| `tests/test_llm.py` | `resolve_provider` all four gates (patched `find_bundled_model`); `find_bundled_model` on `EXPENSE_TRACKER_DATA_DIR` tmp + `test_local_provider_discovers_app_model` auto-enables local; API happy/fail/sanitize/never-touches-requests-when-none; local via `FakeLlama` (generate / error returns None); `gpu_layers==0` preserved, missing GGUF -> diagnostic; OSError/ImportError caught with correct hint (frozen vs source); Vulkan retry; stale-diagnostic clear; `local_runtime_status` four branches; email HTML-escape of `<script>/&/<b>`; settings encrypt (`ai_api_key_enc != plain`); the selected API family is used for summary and narrative |
| `tests/test_ai_safety.py`, `test_ai_sanitizer.py`, `test_ai_retry.py`, `test_ai_repair.py`, `test_ai_providers.py`, `test_gemini_provider.py`, `test_ai_charts.py`, `test_planner_context.py` | redaction, retries, tool-call repair, adapters, chart checks, planner prompt |
| `tests/test_ask_api.py`, `test_agent_mutations.py`, `test_proposal_confirm.py`, `test_desktop_ask.py`, `test_desktop_insights.py` | phone and desktop Ask, confirmed changes, desktop Insights |

Any change to: sanitization length/limits, provider resolution, diagnostic wording, `max_tokens`, `temperature`, `top_p`, per-month context shape, or system-prompt wording must update the corresponding test.

---

## 11. Agent Checklist

- [ ] New analytics helper: does it receive DataFrames/dicts from the caller, return `str/dict/DataFrame`, and never call `q.*` or write DB rows?
- [ ] Budget input came from `settings` (or an explicit DF) and passed `math.isfinite` / `pd.isna` guards?
- [ ] Prompts in `llm.py` used `_sanitize_stat` on **every** free-text and numeric field?
- [ ] Ask prompts in `ai/` used `sanitize_question` for the question and `sanitize_tool_result` for every tool result, and `orchestrate` still caps the history at the last 4 turns × 200 chars?
- [ ] `resolve_provider` is checked before any `requests`/`llama_cpp` import or call?
- [ ] `_get_local_model` cache key still includes `gpu_layers` and clears stale `_last_result` on entry?
- [ ] `sys.frozen` branch covered — diagnostic wording has both “pip install … --extra-index-url …” and “Reinstall Expense Tracker”?
- [ ] Failures leave the Ask transcript clean (no failed assistant message appended)?
- [ ] `generate_*` in `llm.py` catch `Exception` and return `None`, and `orchestrate` returns `error` or `diagnostic`, so the caller’s fallback renders?
- [ ] A new Ask tool is registered in `ai/tool_registry.py`, and its lists stay within `MAX_RESULT_ROWS`?

---

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
