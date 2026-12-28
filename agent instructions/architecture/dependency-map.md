# Dependency Map — Import Graph & Knowledge-File Dependencies

> Source: imports of the root `*.py`, `app_pages/`, `domain/`, `services/`, `ui/`, `infra/`, `ingestion/`, `ml/`, `ai/` and `server/`; validates the `agent instructions/` doc graph.

---

## 1. Layer Dependency Graph

```mermaid
graph TD
  subgraph L5_UI[ L5 UI ]
    Shell[app.py shell]
    Pages[app_pages 18 pages]
    React[desktop_ui React pages]
    DeskApi[server/desktop routes]
    Kit[ui panels, board, formatting]
  end
  subgraph L1_Persist[ L1 Persistence ]
    Persist[(db.py / crypto / app_paths)]
    Cache[queries.py cache]
  end
  subgraph L2_Domain[ L2 Domain ]
    Domain[domain/* / finance / rates / gamification]
    Shim[utils: exports domain, ui, finance again]
  end
  subgraph L2_Services[ L2b Services ]
    Services[services: commands and queries]
  end
  subgraph L3_Ingest[ L3 Ingestion ]
    Ingest[bank_import / pdf_import / ocr / ingestion/receipt]
  end
  subgraph L4_Intel[ L4 Intelligence ]
    Intel[forecasting / insights / llm / ai / ml / market_data]
  end
  subgraph L6_Conn[ L6 Connectivity ]
    Sync[sync_core / api.py / household]
    Notify[notifications]
  end
  subgraph L7_Surf[ L7 Surfaces ]
    MCP[mcp_server]
    GH[github_backup]
  end

  Shell --> Cache
  Pages --> Cache
  Cache --> Persist
  Ingest --> Persist
  Ingest --> Intel
  Intel --> Cache
  Domain --> Persist
  Pages --> Domain
  Pages --> Services
  Pages --> Kit
  Shim --> Domain
  Shim --> Kit
  React -->|HTTP /api/web/v1| DeskApi
  DeskApi --> Services
  Services --> Persist
  Services --> Domain
  Services --> Intel
  Intel --> Services
  MCP --> Services
  Sync --> Services
  Sync --> Persist
  Notify --> Cache
  Notify --> Intel
  MCP --> Persist
  GH --> Persist
  Shell --> Domain
  Shell --> Notify
```

**Invariant:** graph is **acyclic** at the module level. The import cycle risk is `bank_import ↔ forecasting` (categorizer) — resolved by owning the categorizer contract in `forecasting.py` and importing inside functions (see §4). Other modules that need each other (`db` with `utils`, `finance` and `ml`; `services` with `insights`) also import inside functions.

---

## 2. File → Knowledge-Domain Matrix

| File | Domain | Docs it belongs to |
|------|--------|-------------------|
| `app.py`, `ui/` | D1 Shell | `app-shell/shell-and-navigation.md` |
| `auth.py`, `onboarding.py`, `app_paths.py` | D1 | `app-shell/auth-and-onboarding.md` |
| `.streamlit/config.toml`, `Dockerfile, compose.yaml, Caddyfile` | Infra | `app-shell/shell-and-navigation.md` (runtime surface) |
| `db.py`, `queries.py`, `crypto.py` | D2 Persist | `persistence/*` (3 docs) |
| `domain/taxonomy.py`, `domain/money.py`, `domain/periods.py`, `utils.py`, `rates.py` | D3 Taxonomy/Currency | `domain/currency-and-taxonomy.md` |
| `app_pages/log_expense.py, log_income.py, recurring.py, audit_log.py`, `services/commands.py, income_commands.py, recurring_commands.py, undo.py` | D4 Ledger | `domain/transactions-and-recurring.md` |
| `finance.py`, `market_data.py`, `app_pages/budgets, savings, loans, portfolio, big_purchases, travel, forecast, rewards, dashboard(budget)`, `services/` for plan, loans, purchases, savings, portfolio, travel, budgets | D5 Planning | `domain/planning-and-wealth.md` |
| `bank_import.py, pdf_import.py, ocr.py, ingestion/receipt/, app_pages/bank_import_view.py, forecasting(categorizer)` | D6 Ingestion | `ingestion/import-pipeline.md` + `ocr-and-categorization.md` |
| `forecasting.py, insights.py, llm.py, ai/, ml/, app_pages/forecast, insights_view, ask, settings_ai` | D7 Intel | `intelligence/forecasting-and-anomalies.md` + `insights-and-llm.md` |
| `api.py, sync_core.py, app_pages/household, app_pages/settings(sync)` | D8 Sync | `connectivity/sync-and-household.md` |
| `notifications.py, market_data.py, services/alert_emails.py, services/daily_jobs.py` | D8 Notifications | `connectivity/notifications-and-market-data.md` |
| `mcp_server.py, github_backup.py` | D8 Surfaces | `connectivity/external-surfaces.md` |
| `desktop_ui/src/app/`, `server/desktop/` | Desktop app | no file of its own; each topic file has a "Desktop app" note |

---

## 3. Import Fan-Out / Fan-In

**Most imported (central):**

| Module | Imported by | Role |
|--------|-------------|------|
| `utils` | 38 files (most pages, sync_core, mcp, bank_import, 6 services) | Compatibility exports of `domain/`, `ui/`, `finance`, plus a few helpers |
| `db` | 80 files (34 services, 15 desktop route files, 14 pages, queries, auth, sync_core, api, mcp, github_backup) | Source of truth |
| `queries` (q) | 25 files (app.py, 18 pages, rates, insights, notifications); Streamlit only | Cached reads + bump |
| `crypto` | 12 files (db, notifications, github_backup, llm, `ai/`, 4 services, 2 pages) | Single master secret |

**Leaf utilities (they import no other project module at the top):**

| Module | Imports | Dependents |
|--------|---------|------------|
| `finance.py` | stdlib only (`calendar, math, datetime, decimal`) | 5 pages, `utils`, `db`, notifications, 8 services |
| `ocr.py` | the service `ingestion/receipt/service.py`, inside functions | extractors in `ingestion/receipt/`, `services/mail_ingestion.py`. The Log expense page and `server/desktop/activity_receipts.py` call the service |
| `pdf_import.py` | `pdfplumber`, stdlib | `bank_import.py`, `services/bank_import_commands.py`, `ocr.py`, two receipt extractors |

---

## 4. Circular-Dependency Watch: `bank_import ↔ forecasting`

```text
bank_import           → forecasting.suggest_category_and_subcategory (inside functions)
forecasting           → bank_import.categorize_expense, the keyword map fallback (inside functions)
```

**Resolution:** `forecasting.py` owns the model lifecycle (`get_categorizer, _active_categorizer, suggest_category_and_subcategory, clear_categorizers, CATEGORIZER_MODEL_VERSION`); `bank_import.py` is a consumer that asks for a suggestion and has the keyword map (`categorize_expense`). Docs break the cycle by making `forecasting-and-anomalies.md` the contract owner; ingestion docs cross-ref it (see section 9 there). No `import cycle` at runtime because both modules import each other only inside functions that run after both modules load (verify in code if adding top-level imports).

---

## 5. External Dependencies by Domain

| Domain | PyPI packages | Services |
|--------|---------------|----------|
| Persistence | sqlalchemy, sqlcipher3-wheels (optional), cryptography, bcrypt | SQLite file or Postgres via DATABASE_URL |
| Domain | pandas, plotly, qrcode, pillow, openpyxl | — |
| Ingestion | pdfplumber, PyMuPDF, rapidocr + onnxruntime, opencv-python-headless, pytesseract + Tesseract binary (fallback), scikit-learn (categorizer) | — |
| Intelligence | scikit-learn, statsmodels, llama-cpp-python (optional) | Frankfurter, open.er-api, Yahoo, Stooq, OpenRouter/Groq |
| Connectivity | fastapi, uvicorn, requests | SMTP, IMAP, GitHub Contents API |
| Desktop app | pywebview, pywin32 (Windows); npm packages in `desktop_ui/package.json` | open-meteo (Travel) |
| Surfaces | mcp | MCP host (OpenClaw) |

Callers of the ML/LLM packages check import availability and return `None` + diagnostic rather than crash.

---

## 6. Knowledge-File Dependency Edges

```text
README ──needs──► architecture/overview
architecture/dependency-map ─► overview
architecture/invariants ─► overview + dependency-map

app-shell/shell-and-navigation ─► persistence/caching-and-revision + domain/currency-and-taxonomy
app-shell/auth-and-onboarding  ─► persistence/data-model + persistence/encryption-and-crypto

persistence/data-model ─► encryption-and-crypto + domain/currency-and-taxonomy (taxonomy rows)
persistence/caching-and-revision ─► data-model

domain/currency-and-taxonomy ─► persistence/caching-and-revision + architecture/invariants
domain/transactions-and-recurring ─► persistence/* + currency-and-taxonomy (+ intelligence for categorizer, optional)
domain/planning-and-wealth ─► currency-and-taxonomy + data-model + transactions-and-recurring

ingestion/import-pipeline ─► ingestion/ocr-and-categorization + currency-and-taxonomy + caching-and-revision
intelligence/forecasting-and-anomalies ─► persistence/caching + currency
intelligence/insights-and-llm ─► forecasting-and-anomalies (shared models)
connectivity/sync-and-household ─► persistence/* + currency-and-taxonomy + encryption-and-crypto
connectivity/notifications-and-market-data ─► currency + forecasting + caching + external-surfaces(crypto)
connectivity/external-surfaces ─► persistence/* + sync-and-household(Device)
```

**Load discipline validated:** every edge points from a consumer to its dependency — no cycles in the doc graph.

---

## 7. Verification Snippet

To re-derive this map from source:

```powershell
# dump every import/from line with file context
Get-ChildItem *.py, app_pages, domain, services, ui, infra, ingestion, ml, ai, server -Recurse -Filter *.py | Select-String -Pattern "^\s*(import|from)\s" | Sort-Object Path
# or per file
Get-Content db.py | Select-String "import"
```

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
