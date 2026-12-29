# Architecture Overview — Expense Tracker Consumer Edition

> **Entry:** `launcher.py` → `server/desktop/app.py` + `desktop_ui/`. **Writes:** `services/`. **Persistence:** `db.py` + SQLCipher. **Domain:** `domain/`, `utils.py`, `finance.py`, `rates.py`. Read this first — one page to orient any agent.

---

## 1. What This App Is

Single-user-first **personal finance tracker** with household sharing and phone sync. It runs on one PC. All data lives in one SQLite file (SQLCipher-encrypted by default). A React app in its own window talks to a loopback API; a second FastAPI service and an MCP server expose the same DB to phones and AI agents. No microservices, no message bus, no ORM migrations framework — plain SQLAlchemy declarative models with ad-hoc `init_db` migration.

**Primary jobs:** log expenses/income, budgets & fun/travel pools, savings/loans/portfolio, bank/PDF/OCR import, forecasting & insights, notifications, phone sync, MCP & GitHub backup.

---

## 2. Runtime Shape

```text
Desktop window (pywebview) ─► server/desktop on 127.0.0.1, free port ─► services/
Phone app (Expo) ─► FastAPI :8502 (api.py /api/v2/sync) ─┐
OpenClaw  ─► MCP stdio (mcp_server.py)             ├─► same SQLite file
daily jobs, price refresh (threads) ────────────────┘
                                            │
```

---

## 3. Layer Map (bottom → top)

| Layer | Files | Owns |
|-------|-------|------|
| **L0 Infra** | `launcher.py, run_server.bat/.ps1, ExpenseTracker.spec, installer.iss, make_cert.py, requirements.txt` | Start, build, TLS |
| **L1 Persistence** | `db.py, crypto.py, app_paths.py` | 30 tables, SQLCipher+Fernet, WAL, `data_revision` |
| **L2 Domain Core** | `utils.py, finance.py, rates.py, gamification.py, notifications.py` | Categories, currencies, math, rules |
| **L2b Services** | `services/*`, `domain/*` | Every write: one transaction, audit, idempotency keys, revision checks |
| **L3 Ingestion** | `services/bank_import_commands.py, pdf_import.py, ingestion/*, ocr.py` | Normalize → review → persist |
| **L4 Intelligence** | `forecasting.py, ml/*, ai/*, llm.py, market_data.py` | Forecast, anomalies, Ask |
| **L5 UI** | `desktop_ui/*` with `server/desktop/*` | Forms, tables, navigation |
| **L6 Connectivity** | `api.py, sync_core.py`, household | Pairing, sync, sharing |
| **L7 Surfaces** | `mcp_server.py, github_backup.py` | Agent & backup integrations |

**Dependency direction:** UI → services → db; ingestion → db + forecasting(categorizer); intelligence → services; connectivity → db + crypto + sync_core; everything → utils + crypto. No domain bypasses `bump_data_revision()`.

---

## 4. Tech Inventory

| Concern | Library | Notes |
|---------|---------|-------|
| UI | React, Vite, TypeScript in `desktop_ui/`; `pywebview` for the window | Built to `desktop_ui/dist` |
| DB | `sqlalchemy 2.0`, `sqlcipher3-wheels 0.5.7`, `sqlite3` fallback | `DATABASE_URL` overrides to Postgres (no encryption then) |
| Crypto | `cryptography Fernet`, `bcrypt 4.0` | Master secret → SQLCipher key (SHA-256) + field encryption |
| Data | `pandas 2.0`, `openpyxl, pyyaml, qrcode, pillow` | DataFrames everywhere; Excel export via `utils.to_excel` |
| ML | `scikit-learn 1.4, statsmodels 0.14, pytesseract, pdfplumber 0.11` | All optional — graceful None on missing |
| Sync | `fastapi 0.110, uvicorn 0.29, httpx, requests` | Pairing + sync, GitHub Contents API |
| Agents | `mcp 1.9` | MCPServer stdio (default) / 127.0.0.1 http |

---

## 5. Where State Lives

| State | Location | Access |
|-------|----------|--------|
| **Source of truth** | `state_dir()/expense_tracker.db` (or `DB_PATH`, or Postgres via `DATABASE_URL`) | `db.get_session()` scoped by `user_id` |
| **Revision** | `users.data_revision` + `user_settings.*` | `db.bump_data_revision(user_id)` in every write, also for household members |
| **Session** | `server/desktop/sessions.py` | Server-side, cookie and CSRF token, lost on restart |
| **In-memory** | `auth._attempts`, `api._pair_attempts`, `rates._fetch_cached(ttl1800)`, `llm._local_cache`, categorizer model dict | Process-local, lost on restart — never source of truth |
| **Files** | `data/.secret_key` (Fernet), `data/backups/*.db` (30d), `models/*.gguf` | Never committed; key never uploaded |

---

## 6. Start and pages

See `../app-shell/shell-and-navigation.md`.

---

## 7. Cross-Cutting Concerns

- **User scoping:** every `db.*(user_id, ...)` filters `user_id`; admin flag exists but not used for cross-read.
- **Category taxonomy:** `utils.CATEGORIES` (12 cats) + `TAXONOMY_MIGRATION` applied at `db._migrate` and `sync_core.validate_fields`. See `domain/currency-and-taxonomy.md`.
- **Currency:** amounts stored dual `amount + amount_eur` (`to_eur` at write, `fmt` at read). Sync stores canonical Eur; display converts via `rates[DC]`.
- **Phone access:** only through the phone app and the sync API (port 8502, HTTPS, pairing code as a QR code). Rules: `mobile/sync-transport.md`.
- **Background work:** GitHub backup, market refresh, email sending all daemon threads — never block UI; markers only after confirmed delivery.

---

## 8. Where to Go Next

- Need the dependency graph → `dependency-map.md`
- Need flows spanning multiple docs → `execution-flows.md`
- Need rules that bite across domains → `invariants.md`
- Task-specific routing → `../README.md` context router
