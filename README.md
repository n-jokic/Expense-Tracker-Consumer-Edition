# 💰 Expense Tracker — Consumer Edition (v1.2.1)

A personal finance app with expense/income/savings logging, budgets, forecasting,
auto-insights, gamification, bank-statement import, households, email alerts, a
stock portfolio tracker, and an (experimental) phone sync API — all in one
self-hosted Python app.

There are three ways to use it. All of them work on one database on your PC:

| Interface | What it is | State |
|---|---|---|
| **Browser app** (Streamlit) | A server on your PC. Any device on the same Wi-Fi opens it in a browser, so there is nothing to sync | The default. The [feature guide](#feature-guide) describes it |
| **Desktop app** (React, own window) | The new interface, [started with `--desktop`](#new-desktop-app-preview) | Preview. It covers almost all pages; the open points are in [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) |
| **Phone app** (Expo/React Native) | Works offline and [syncs with the PC](#phone-sync-api-experimental--exporeact-native-companion) | Experimental, not tested on a physical phone |

---

## What's new in 1.2.1

This is a reliability and hardening release for the packaged desktop app:

- **Reliable packaged startup** — the Windows launchers validate a
  repo-local interpreter before starting, the packaged executable reports
  diagnostics (`--smoke`, `--ocr-smoke`), and the single-instance /
  clean-upgrade guards keep older launcher instances from fighting the new
  release.
- **Explicit receipt OCR policy** — the receipt page keeps calling the
  service-owned RapidOCR pipeline directly and discloses the typed local
  fallback in the review UI; receipt images are never uploaded.
- **Safer upgrades** — the installer preserves user data under
  `%LOCALAPPDATA%\ExpenseTracker`, never deletes user data on
  uninstall/install, detects the WebView2 Evergreen runtime through the
  official registry keys, and only then downloads the evergreen
  bootstrapper with an explicit offline failure path.
- **Sync v4 groundwork** — the sync service and protocol contract move to
  the v4 document shape with golden-fixture drift gates.
- The application remains Streamlit-based in 1.2.1 — no framework rewrite;
  the release focuses on packaged startup, upgrades, and protocol hardening.

<details>
<summary>What's new in 1.2.0</summary>



This is the corrected visible feature release. It makes the desktop app feel
like one product while keeping the local services that already have coverage:

- **shared visual shell and KPI-first dashboard** — pages use the same shell,
  panel treatment, and main period controls (Month, Quarter, Year, Custom).
- **Visible safe three-recipe AI dashboard panel builder** — it offers exactly
  three validated recipes (spending trend, category spending, and top
  merchants). It previews and saves read-only panels; it does not execute
  generated code or arbitrary SQL.
- **local ML readiness links** — the dashboard and [ML model guide](#-how-the-ml-models-work)
  point to the local data/readiness path without silently
  training or enabling a model.
- **Receipt OCR policy** — the receipt page calls the service-owned RapidOCR
  pipeline directly. A typed local fallback is disclosed in the review UI;
  images are never uploaded by the receipt flow.
- **overview-first Travel and Portfolio** — each page leads with its period
  overview and evidence before configuration or import details.
- **Mobile remains an Expo/React Native companion** — it is still a companion
  to the shared desktop/server ledger, not a duplicate of every desktop page.

Upgrade preserves user data under `%LOCALAPPDATA%\ExpenseTracker`; reinstalling
the application package does not remove that database or its backups.

</details>

Streamlit was kept because it reuses the tested local Python finance/ML
services and keeps the desktop/server and companion workflows aligned. We will
reconsider that choice if the product needs offline browser state, complex drag-drop
interactions, or native-window requirements that Streamlit cannot
support cleanly.

Release validation of 1.2.0 (August 2026): the full Python suite passed
(1,097 tests), `pip-audit` reported no known vulnerabilities in the installed
dependencies, and the packaged executable passed its app, OCR, Streamlit, and
phone-sync API checks. The installer is not in the repository; `build_exe.bat`
creates it.

---

## Fixed in v1.1.1

- The installed desktop shortcut now starts Streamlit in production mode, so
  its fixed port no longer conflicts with the development-mode default inferred
  inside a PyInstaller bundle.
- The phone-sync API now starts correctly from the windowed executable when
  Windows provides no console output streams. Windowed API diagnostics are
  retained in `%LOCALAPPDATA%\ExpenseTracker\api.log` with bounded rotation.

If you installed v1.1.0, close its remaining `ExpenseTracker.exe` processes and
run the v1.1.1 installer over the existing installation. User data under
`%LOCALAPPDATA%\ExpenseTracker` is preserved.

---

## What's in v1.1

v1.1 is a functional and packaging release. It improves the places where the
app is used every day without claiming a complete visual reskin:

- **Dashboard periods** — switch the dashboard between Month, Quarter, Year,
  and a Custom date range. The selected half-open range drives the dashboard
  KPIs, comparisons, charts, budgets, savings activity, and largest-expense
  list. Validated charts from **Ask your data** can be saved as read-only,
  period-aware dashboard panels.
- **Easier first setup** — the onboarding wizard accepts opening unallocated
  cash, savings goals/term deposits, current loan balances, and stock/ETF
  holdings, then shows a reconciliation preview before committing the opening
  position.
- **Portfolio evidence** — the Portfolio page leads with local Generic/IBKR
  CSV import, previews rejected or conflicting rows before writing, and keeps
  immutable transaction, lot, fee, FX, and broker-evidence details alongside
  the current holding projection.
- **Travel periods** — travel reporting follows the same Month, Quarter, Year,
  and Custom filters, with exact calendar-day budget proration and clearer
  trip pacing/over-budget states.
- **Local OCR posture** — RapidOCR with the small PP-OCRv6 model is the normal
  CPU path, with the service-owned typed Tesseract fallback. The UI identifies
  the fallback engine when it is used. OvisOCR2 remains an optional loopback
  adapter for internal use, not a receipt-page setting.
- **Mobile direction** — the companion remains Expo/React Native, now with
  encrypted local storage, task-oriented navigation, offline editing, pairing,
  and foreground sync. It is still a companion app, not a one-for-one copy of
  every desktop page.

### Source preview versus the installed desktop app

The browser view started by `run_server.bat` reads the current checkout. An
already-installed `ExpenseTracker.exe` reads the files bundled when that
installer was built, so editing the repository—or restarting an old shortcut—
does not update its UI. Use the source preview while developing; rebuild and
reinstall the package when you need the desktop app to contain the new code.

---

## What's in v1.0 — feature overview

**Everyday money** — expense/income logging with inline editing, trash &
restore; recurring bills and **recurring income templates** that post on
their due day; budgets with scope correction; savings goals with posted
balances, daily accrual, monthly interest and term deposits; loan tracking
with early-repayment surcharges, archive/reopen and a debt-free countdown.

**Planning & wealth** — a savings-rate dashboard, forecasting with
candidate/active model states and audited activation, a stock portfolio
with live quotes, **FIFO lot accounting and partial sells** that keep the
ledger zero-sum, funding-linked wishlists with atomic buy/refund, and a
**trip planner** that budgets a trip and reports what you actually spent
in its date range.

**Intelligence** — ML suggestions and anomaly detection, weekly email
digests, an Insights narrative, and an ask-your-data chat. The AI
assistant supports local Gemma plus OpenAI-compatible, Anthropic and
**Gemini** APIs behind a router/orchestrator with an output-sanitizer
boundary and validated charts.

**A reversible agent** — the assistant and the OpenClaw/MCP integration
can log expenses and income, edit or soft-delete entries, manage
recurring templates, and link purchases to goals through nine audited,
**undoable** mutation commands. Guard rails: a confirmation card for
new entries over your threshold (default EUR 500) and for every edit and
delete, a 20-per-day rate cap, a kill-switch allowlist, dry-run previews, and
undo/redo cards in the chat. A new entry up to the threshold is booked at once
and shown with an Undo card.

**Capture** — receipt OCR with line-item review and reconciliation,
bank-statement import with a learned merchant/category classifier, and
**email staging**: paste an order/shipping email (or fetch UNSEEN mail
from a configured IMAP inbox with an encrypted app password) and accept
or discard per-item booking candidates.

**Households** — invite-code membership, combined views, stale-membership
re-derivation, an **owner role** who can remove members (every device's
cache invalidates immediately) and configure what members see per area
(budgets / income / loans: hidden, visible or editable; expenses always
shared), with ownership transfer when the owner leaves.

**Your own taxonomy** — rename categories and subcategories, add your
own, and every picker, chart, import and the AI follow your taxonomy.

**Platform** — SQLCipher AES-256 encryption with automatic first-run
migration, encrypted GitHub backups with a restore CLI, a fun-money
rewards economy with custom milestones, a single-machine multi-profile
household model, and a consistent UI kit (one canonical KPI band, panel
shells, shared palette enforced by tests).

---

## Table of contents

1. [Quick start](#quick-start-windows)
2. [Using it from your phone](#-using-it-from-your-phone)
3. [Outside your home network](#-using-the-app-outside-your-home-network)
4. [Feature guide](#feature-guide)
5. [Backing up to GitHub (free)](#-backing-up-to-github-free)
6. [AI assistant (local Gemma / API key)](#-ai-assistant-local-gemma--api-key)
7. [AI assistant access (OpenClaw / MCP)](#-ai-assistant-access-openclaw--mcp)
8. [How the ML models work](#-how-the-ml-models-work)
9. [Currency model](#currency-model)
10. [Security notes](#security-notes)
11. [Configuration](#configuration)
12. [Project structure](#project-structure)
13. [Running tests](#running-tests)
14. [Hosting (VPS / server)](#hosting-later-vps--server)
15. [Roadmap](#roadmap)
16. [Documentation map](#documentation-map)

---

## Quick start (Windows)

```bat
:: one-time setup (Python 3.12; uv is also supported by the launch scripts)
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt

:: every time you want to use the app
run_server.bat
```

`run_server.bat` (or `run_server.ps1`) validates `.venv` (then
`.venv-managed`), can create `.venv` with `uv` when neither is usable, installs
missing dependencies, and starts the server on `0.0.0.0:8501` over plain
**HTTP**. It does not silently use an unrelated global Python interpreter.

Open **http://localhost:8501** on the PC.

### New desktop app (preview)

The new interface needs one build with [Node.js](https://nodejs.org/) (CI uses
26.7.0). Repeat the build after the frontend changes:

```bat
cd desktop_ui
npm ci
npm run build
cd ..
.venv\Scripts\python.exe launcher.py --desktop
```

- It opens its own window, and starts the phone sync API on port 8502. It
  listens only on this PC, so a phone browser cannot open it.
- Close the server of `run_server.bat` first, because both use port 8502.
- **It uses another data folder than `run_server.bat`:**
  `%LOCALAPPDATA%\ExpenseTracker` instead of `data\`. If that folder is empty,
  the first start copies `data\` into it. Later changes in one folder do not
  appear in the other. Set `EXPENSE_TRACKER_DATA_DIR` to use the same folder
  for both.
- Without `--desktop`, `launcher.py` and the installed shortcut start the
  browser app. In an installed copy, run `ExpenseTracker.exe --desktop`.

> **First run on an existing installation:** the database is encrypted once,
> automatically (SQLCipher, AES-256). The key lives in `data/.secret_key` —
> keep it safe (see [Security notes](#security-notes)): it is deliberately
> never included in backups, and losing it means losing your data.

> **Initial data:** a new account's setup wizard can enter opening cash,
> savings, term deposits, loans, and stock/ETF holdings in one reviewable
> snapshot. It preserves existing rows if onboarding is resumed or retried.

### Repair a stale Windows checkout

If a checkout was created with a Python installation that has since moved or
been removed, do not keep using its old `.venv` launcher. Install Python 3.12
(or `uv`) and recreate the canonical environment from the repository root.
This replaces only the broken virtual environment, not your database:

```bat
py -3.12 --version
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Then preview the current source with `run_server.bat` and open
`http://localhost:8501`. If `py -3.12` is unavailable, install `uv` and let
the launcher create `.venv` with `uv venv --clear --python 3.12 .venv`.
If the launcher reports a missing interpreter or dependency, repair the
environment first instead of falling back to an older packaged executable.

### 🖥️ Windows installer (optional — no terminal needed)

Build `dist\installer\ExpenseTracker-Setup.exe` once. It needs Python 3.12,
Node.js with npm (the build includes the new desktop app) and Inno Setup 6.
Without Inno Setup the build stops after the program folder
`dist\ExpenseTracker`:

```bat
build_exe.bat
```

Run the installer — it bundles the current checkout's Python/Streamlit app and
SQLCipher, installs under Program Files, and starts the app plus the phone-sync
API without a system Python. The optional local-AI runtime is bundled only when
`requirements-ai.txt` was installed in the build environment before running
`build_exe.bat`. User data is kept in
`%LOCALAPPDATA%\ExpenseTracker` and survives uninstall.

To make repository changes visible in the installed desktop app, close the old
launcher, run `build_exe.bat` from this checkout, and run the newly generated
`dist\installer\ExpenseTracker-Setup.exe`. The build performs its packaged
smoke check before producing the installer. Reinstalling the package does not mean deleting
`%LOCALAPPDATA%\ExpenseTracker`—that is where the user database and backups
live.

> **Windows Application Control:** locally built executables are unsigned.
> Smart App Control or an organization policy may therefore block the packaged
> smoke check or installer. Keep the policy enabled; use `run_server.bat` to
> run the verified source build, or sign the release artifacts with a publisher
> certificate trusted by that policy before distributing them.

> The app serves **plain HTTP** on your home network by default. Want HTTPS
> for browsers instead? Set `EXPENSE_TRACKER_TLS=1` before you start
> `run_server.bat`, `run_server.ps1` or the launcher — it generates a
> self-signed certificate in the `certs` folder of the data folder (once) and
> serves the app over HTTPS. Your browser will ask you to
> accept the certificate the first time. The phone sync API uses HTTPS with
> the same certificate in every case, unless you set `EXPENSE_TRACKER_TLS=0`
> (see [sync transport](./mobile/sync-transport.md)).

## 📱 Using it from your phone

1. Make sure the phone is on the **same Wi-Fi** as the PC.
2. Start the server with `run_server.bat`.
3. In the app sidebar you'll see a **QR code** under "Phone access" — scan it
   with the phone camera (Android: Google Lens; iOS: camera app) and the app
   opens in the phone's browser.
4. You can also type the address shown when the server starts, e.g.
   `http://192.168.1.23:8501` or `http://DESKTOP-NAME:8501`.

**First run only:** if Windows Firewall asks, allow access on **Private
networks**. If no prompt appears and the phone can't connect, allow the port
manually (run as Administrator):

```bat
netsh advfirewall firewall add rule name="Expense Tracker 8501" dir=in action=allow protocol=TCP localport=8501 profile=private
```

**Tip:** give the PC a fixed IP (DHCP reservation in your router) so the URL
stays the same forever.

> The server must be running on the PC for the phone to connect. Data lives in
> `%LOCALAPPDATA%\ExpenseTracker\expense_tracker.db` for the installed app
> (automatic daily backups are saved to `backups/`). Source installs continue
> to use `data/`.

## 🌍 Using the app outside your home network

Three options, in order of simplicity:

1. **Tailscale (recommended, free).** Install Tailscale on the PC and on the
   phone; both join your private encrypted network. From anywhere, open the
   app at the PC's tailnet address (e.g. `http://pc-name:8501`) — exactly like
   being on the home Wi-Fi. Nothing is exposed to the public internet.
2. **Cloudflare Tunnel (browser only, free).** Run `run_tunnel.bat` after
   installing `cloudflared` — you get a public `https://…trycloudflare.com`
   URL that works from any network. ⚠️ The URL is public: set
   `ALLOW_REGISTRATION=false` first (env var or `.streamlit/secrets.toml`).
3. **Self-host on a VPS.** `docker compose up -d`, put Caddy (see `Caddyfile`)
   or nginx in front for HTTPS, set a domain, and optionally point
   `DATABASE_URL` at a PostgreSQL instance. Compose has registration switched
   off, so [create the first account](#hosting-later-vps--server) before you
   open the server to the internet.

---

## Feature guide

This guide describes the browser app. The desktop app does the same work on its
own pages; [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) lists each
action and the differences.

The app is organised into six navigation groups: **Overview**, **Track**,
**Plan**, **Understand**, **Play**, and **Household & Data**. Your panel collapse/layout
choices are saved per account (atomically); if a change cannot be saved, a
small warning tells you it will reset on reload instead of failing silently.

### Overview — Dashboard

- **KPI cards** for the selected period (month / quarter / year / custom): income,
  expenses, saved, net balance, and savings rate — with period-over-period
  deltas.
- **Task hub**: one-click links to log an expense, log income, and set budgets,
  an **Upcoming bills** list (recurring bills due within 7 days), and
  **Recent activity** (your 5 latest expenses) — all visible even when you
  have no data yet.
- **One-tap logging**: ☕ Coffee, 🍔 Lunch, and 🚌 Transit buttons log a preset
  everyday expense in a single click (logged under the matching
  category/subcategory, editable later like any expense). You can change the
  buttons and their amounts.
- **Last 7 days**: a mini sparkline of daily spending right under the KPIs.
- **Net worth strip**: today's savings balances + portfolio value − total
  debt, so the whole financial picture is one glance away.
- **Budget alerts & progress bars** for the current month, including the
  "near limit" (≥ 85 %) and "exceeded" states.
- **🎈 Fun money**: a guilt-free monthly allowance across categories you pick;
  milestone bonuses are added automatically in the month they're earned.
- **Charts**: spending by category (pie), budget vs actual, top-10 largest
  expenses, monthly trends, and cumulative net cash flow.
- **Custom panels** saved from validated Ask-your-data charts; panels are
  read-only, owner-scoped, capped, and follow the selected dashboard period.
- **Debt KPIs**: total debt across loans and the projected debt-free date.
- **Personal vs Household view**: switch to the household view to see combined
  household spending (see *Household* below). In household mode, personal
  income, savings, budgets, loans, and fun money are hidden so nothing is
  mixed into misleading totals.

### Track — logging

**Log expense** (`app_pages/log_expense.py`)

- Multi-currency amounts with subcategories and notes; the EUR base value is
  computed from the current rate table and stored **together with the original
  amount and currency**, so later rate changes never rewrite history.
- Optionally save the entry as a **recurring template** in one tick.
- **Receipt scanning (OCR)**: photograph or upload a receipt; the local
  RapidOCR service reads it **on the server** (the phone only sends the photo),
  with a disclosed local fallback, and extracts not just the
  total but **individual line items** (including `2 x 289,99` quantity rows)
  and reconciles them against the printed total. You review **each extracted
  row** — keep/edit/reject per item — and nothing is saved until you confirm;
  when the rows don't sum to the receipt total (or document confidence is
  low) the page says so and requires an explicit "import anyway"
  confirmation. A saved receipt becomes one atomic multi-item expense group
  with the source total retained. Images are kept in memory only and are
  never uploaded to a cloud service.
- **History editor**: search and filter all expenses, edit any field inline
  (paginated, "Showing X–Y of N"), and trash/restore rows. Deleted rows are
  **soft-deleted** and can be restored; the data is never silently destroyed.
- Excel export of the expense list (formula-safe, see Security).

**Log income** (`app_pages/log_income.py`)

- Income types: **Salary, Hourly, Bonus/Raise, Freelance, Investment, Rental,
  Other**. Hourly entries store hours × rate and compute the total.
- Big-purchase work-hours use a weighted rate from valid Hourly entries
  (`sum(actual EUR) / sum(hours)`); if none exist, the configured salary is
  converted to EUR and divided by 160. The old manual hourly setting remains
  only for compatibility.
- One-tap monthly salary logging, salary-cycle projection, and automatic
  **raise detection** (a salary entry higher than every earlier one).
- Every entry can be **edited after the fact** — date, source, income type,
  actual/budgeted amount, currency, and notes, via an "Edit an income entry"
  dialog — and editing touches only that row.
- Soft-delete + restore, like expenses.

**Savings** (`app_pages/savings.py`)

- Named goals with a target; log **deposits and withdrawals** (balances are
  computed from the entry history and displayed verbatim — a legacy negative
  balance is shown as-is instead of being clamped to zero). Creating a goal is
  as simple as logging the first entry — the target and interest rate you give
  it become the goal's.
- **Goal cards** make a goal easy to manage after creation: every goal has
  **Deposit**, **Withdraw**, **Edit goal** and **Delete goal** actions right on
  the card.
  - *Edit goal* renames the goal (across all its entries and term deposits),
    and sets its **target and interest rate** — applied to all of the goal's
    entries; the balance chain recomputes automatically.
  - *Delete goal* moves every entry to the trash (restorable) and removes its
    term-deposit accounts.
- **Interest — daily accrual, monthly posting**: savings goals accrue
  interest **daily** on the posted balance at the goal's annual rate
  (ACT/365), and each completed month posts one interest income entry plus
  one goal credit — exactly once, idempotent even if you log more events
  later retroactively. Posted interest becomes spendable goal principal;
  the *current* month's accrual is display-only until the month completes.
  Early-withdrawal policy is explicit per goal: an optional
  **early-withdrawal rate** applies to withdrawals before maturity-style
  targets, otherwise principal-only with no invented interest.
- **Term-deposit accounts**: open one or several accounts *under a goal* —
  each has its own amount, currency, **fixed annual interest rate**, start date
  and **maturity date**. Interest is paid **once, at the end of the term**
  (not compounded monthly). The card shows the current and maturity values,
  the days remaining; at maturity you can withdraw into the goal with one
  click, or settle **early** — using the account's optional early annual rate
  if set, otherwise principal-only (no penalty is ever guessed). Accounts,
  goals, and locked value also count towards the goal's progress bar and the
  "Locked (term)" KPI.
- Individual entries remain editable (date, amount, target, interest rate,
  notes) via "Manage savings entries", and everything is soft-delete/restore
  supported (including trashed term deposits).

### Editing & history safety (applies everywhere)

Almost every entry in the app can be edited or corrected after it was
created, with one consistent rule: **editing never rewrites the history that
was already recorded.**

| Entry | Editing | History guarantee |
|---|---|---|
| Expenses | Inline in the history editor (all fields, paginated) | Each expense stores its own original amount/currency/EUR value; edits rewrite only that row |
| Income | "Edit an income entry" dialog (date, source, type, amount, currency, budgeted, notes) | Only that row changes |
| Savings entries | "Manage savings entries" dialog (date, amount, target, interest, notes); goals via "Edit goal" | The balance **chain** recomputes from that entry forward — that's the intended math, no other rows are rewritten |
| Term deposits | "Edit" dialog (name, amount, currency, rate, dates, goal) | Only that account changes; logged goal entries are untouched |
| Budgets | Re-save the same year/month/category/subcategory scope — it upserts | One row per scope, never duplicates |
| Recurring templates | "Edit" dialog (description, expected amount, currency, due day, start month, notes, active) | **Past logged expenses are untouched** — they keep the amounts/categories they were saved with and only link back to the template |
| Loans | "Edit" dialog (name, principal, currency, rate, term, payment day, start date, status, notes) | Logged payments are untouched; the amortization math simply recomputes |
| Big purchases | "Edit" dialog (name, category, price, currency, usage, importance, notes) | The expense logged at purchase time (if any) is untouched |
| Holdings | Quantity (Manage holdings) | Cost basis and price-snapshot history stay as recorded |

Deletions are equally careful: expenses/income/savings are **soft-deleted**
(trash + restore), and destructive actions (holding removal, loan deletion,
purchase confirmation, budget rows, device revocation, account deletion)
require confirmation dialogs. Every change is written to the **audit log**.

**Bank import** (`app_pages/bank_import_view.py`)

- CSV import for **Revolut, N26, Wise, and generic** formats, plus **PDF bank
  statements** (pdfplumber extracts both tables and free text).
- Locale-aware number parsing (e.g. `1.234,56`, Serbian dot-thousands
  `1.234` = 1234, and signed/comma-thousands forms like `-1.234` or `1,234`
  = ∓1234 — identical to the PDF parser), day-first date parsing with an
  ambiguity heuristic (so `05/02/2025` is 5 February, never May 2), and
  debit/credit detection — statements whose bank exports debits as POSITIVE
  amounts get an "inverted sign convention" checkbox.
- The **generic** CSV format detects the amount column by common names
  (`Amount`, `Value`, `Debit/Credit`, `Sum/Total`, plus localized ones like
  `Betrag`, `Iznos`, `Bedrag`), falling back to the last column only for
  truly unknown schemas.
- **Auto-categorisation**: your learned classifier first (see ML section),
  then a keyword map as fallback.
- A review editor lets you correct categories and untick rows before import;
  the EUR value is recalculated from what you edited, and duplicates (both
  against the database and within the same upload) are skipped.

### Plan — budgets & commitments

**Budgets** (Plan → **Budgets** — its own page, no longer buried in Settings)

- **Overall monthly budget** entered in your display currency with a live EUR
  preview (stored as the EUR base value), plus a live progress bar of this
  month's actual spending against it.
- **Category budgets** with optional subcategory granularity. Each scope
  (year, month, category, subcategory) is unique — saving the same scope again
  updates it. When subcategory budgets exist they are authoritative for that
  category; otherwise the whole-category budget applies. Overlapping rows are
  never summed together.
- The page shows **per-category progress bars for the current month** next to
  the add form and the full row table.
- Budgets feed the dashboard progress bars, in-app toasts, and optional email
  alerts.

**Recurring expenses** (`app_pages/recurring.py`)

- Templates with category, subcategory, description, **typical amount and
  currency**, optional **due day**, optional **start month**, notes, and
  active flag.
- A monthly checklist shows every due template; **"Log now"** opens a popover
  prefilled with the expected amount so you can record the **actual** amount
  (which may differ).
- **Fully editable**: description, expected amount, currency, due day, start
  month, and notes can all be changed later — **editing a template never
  rewrites expenses already logged**. Past entries keep the amounts and
  categories they were saved with; they only link back to the template so the
  checklist knows the bill was logged this month.
- Templates only appear in checklists, reminders, and "upcoming bills" from
  their start month onward; "Remove" deactivates (never deletes).
- Active templates are grouped by category and can be dragged within or
  between categories; the order is persisted. Each category group can also be
  collapsed/expanded and reordered with keyboard-accessible ▲/▼ buttons, and
  that arrangement persists across sessions too. Moving a template clears a
  subcategory that is not valid for its new category.

**Loans** (`app_pages/loans.py`)

- Principal (any currency), annual interest rate, term in months, start date,
  and payment day.
- **Real amortization against your actual payment history**: the schedule
  attributes each logged payment to its due month (payments made off the due
  day still count), accrues interest monthly, and reports remaining balance,
  remaining months, payoff date, interest paid/remaining, and total cost.
  Missed or partial payments extend the payoff date. A logged payment reduces
  the principal **immediately** — even before that month's payment day arrives.
  A month's interest is booked when its due date passes **or when a payment is
  applied to it** (whichever comes first), so paying early — or logging several
  payments before the first due — still accrues interest instead of treating
  the loan as interest-free.
- The first due date is the first payment day **on or after** the start date
  (no phantom first month), and the remaining-payment count rounds up so a
  €149 balance at €100/month correctly needs 2 payments.
- **Editable terms** (name, principal, rate, term, payment day, start date,
  status, early-repayment surcharge): editing recomputes the schedule but
  never touches logged payments.
- Each loan has an optional early-repayment surcharge: fixed in the loan
  currency or a percentage of the entered principal (default 0). The separate
  Early repayment action logs one expense for principal plus surcharge; only
  principal reduces the balance, while the surcharge is included in interest
  paid. The next installment shows its interest/principal split.
- **Paid-off loans can be archived** (hidden from active lists, history and
  payments kept) and **reopened** later; archiving is bookkeeping, never
  deletion.
- Email reminders N days before the due day; deleting a loan keeps its payment
  expenses.

**Big purchases** (`app_pages/big_purchases.py`)

- Wishlist items with price, expected usage (hours/month), and importance
  (1–5), plotted on a **4-quadrant priority matrix** (Quick wins / Plan & save /
  Maybe later / Reconsider).
- Status flow: wishlist → saving → **bought**, with a confirmation dialog that
  logs the purchase as an expense in one step. Buying is **atomic and
  funding-aware**: the item can be linked to the savings goal (or unallocated
  cash) that funded it, and buy/refund are single transactions — a **refund**
  reverses the expense, releases the goal link, and puts the item back on the
  wishlist, all auditable.
- Bought rows remain recoverable in a collapsed **Archived** section. Active
  rows are compact cards grouped by category and can be dragged to reorder or
  move between categories; the order is persisted.
- Name, category, price, usage, importance, and notes are editable; deleting a
  wishlist row never touches the expense logged at purchase time.

**Travel budget** (`app_pages/travel.py`)

- A yearly allowance (custom amount per year) with a category pool for flights,
  hotels, and vacation spending; Month/Quarter/Year/Custom filters prorate the
  allowance by covered calendar days and report on-pace/over-budget status.

**Portfolio** (`app_pages/portfolio.py`)

- Track stocks/ETFs by symbol with quantity, currency, and cost basis. The
  page leads with Generic and IBKR CSV import: preview rows before commit,
  resolve rejected/conflicting entries, and retain immutable transaction and
  open-lot evidence instead of treating the holding total as the ledger.
- **Free daily prices** from Yahoo Finance with a Stooq CSV fallback;
  refreshes automatically in the background once per day (never blocks the UI)
  or on demand.
- KPIs: current value, invested, gain and gain %; allocation pie; and a
  **value-over-time** chart. Every price snapshot stores the **quantity and
  currency rate at snapshot time**, so historical values stay exact even if
  you later edit the quantity or the rates change (rows from before this
  feature are labelled "≈ estimated").
- Holdings can be edited (quantity) or removed with a confirmation dialog
  (removal also deletes the holding's price history).

### Understand — analysis

**Forecast** (`app_pages/forecast.py`)

- Projects this month's total spending with three methods: period average,
  last-7-days burn rate, or the **ETS machine-learning forecast** (see ML
  section), compared against your monthly budget.
- Salary-cycle awareness: spending between paychecks is scaled to the salary
  period.

**Insights** (`app_pages/insights_view.py`)

- Month-over-month comparisons, top merchants, no-spend days, savings
  projection, raise/bonus highlights, subscription detection, anomaly scan,
  spending-pattern clustering, and budget suggestions (all explained in the ML
  section below).
- With an AI provider configured, an optional **"In short"** narrative
  summarizes the month in plain language on top of the cards.

**Ask your data** (`app_pages/ask.py`)

- A chat with your own finances, powered by the same AI assistant: ask
  "how much did I spend this month?", "what was my biggest category?", or
  "what did I spend at the grocery store?" and the model answers from a
  **sanitized numeric snapshot** of your data (aggregates plus sanitized
  names/descriptions of goals, loans, bills, and your recent transactions —
  newlines stripped, values capped). With the local Gemma provider nothing
  leaves the machine; with an API provider only that sanitized snapshot is
  sent.
- **Follow-ups keep context**: the last few turns are re-sent (sanitized)
  with each question, so "and what about groceries?" builds on the previous
  answer. A caption shows which provider/model is answering.
- The model may do simple arithmetic on the provided numbers but is prompted
  to never invent figures — and to say so when the data can't answer. Answers
  are conversational help, not an audit trail: double-check against the pages
  themselves. Without a provider the page explains how to set one up.

### Household & Data

**Household** (`app_pages/household.py`)

- Create a household with a **shareable invite code** (always visible with a
  copy block after creation, plus a **Regenerate** button to revoke a leaked
  code), join via a code, and leave.
- The dashboard's household view combines expenses across members while
  keeping personal income/savings/budgets/loans separate — no misleading
  mixed totals. The combined view shows expenses of **current** members:
  expenses logged while someone was a member stay on their own account when
  they leave, and joining never reveals another member's pre-membership
  history.

**Audit log** — every create/update/delete across the app is recorded with a
timestamp, table, record id, and details; exportable to Excel.

**Settings** also contains: currency & rates, travel, notifications (SMTP +
optional AI assistant), account (display name, password change, account
deletion with typed confirmation), data export/backup (incl. GitHub), and
phone sync. Budgets and fun money live on their own pages (see above).

### Gamification & fun money

**Rewards & badges** (Play → **Rewards** — its own page)

- **Fun money**: allowance and the fun-category pool are edited right on the
  page (no more digging through Settings), with this month's spend progress and
  active/queued milestone bonuses.
- **Badge wall**: the full 40-badge catalog as a grid — earned badges show
  their unlock date and reward, locked ones show the requirement and a cheap
  progress hint where computable (e.g. "23/50 expenses", "5/7 streak days").
- **Streaks**: current and best logging streak, plus the next-badge hint.
- **Recent unlocks**: the newest badges with their dates.
- **My milestones**: create your own goals with a fun-money reward — pick a
  metric (expenses count/total, income, savings balance, logging streak, or
  categories used), a target, and a reward in €. Each milestone is evaluated
  from your data on every app start, awarded **once**, and its reward lands in
  next month's fun money exactly like badge rewards. Progress bars show how
  close each open milestone is; delete any time.
- The page is organized as **Milestones** first and **Badges** second. The
  Badges tab groups earned and locked cards, shows progress hints, streaks,
  and recent unlocks.

- **Streaks and badges**: logging streaks (7/30 days), first expense/income,
  first budget, first salary, budget keeper (full month under budget), saving
  €100/€1,000/€10,000, logging 50/200 expenses, reaching a savings goal, a
  zero-entertainment month, raise earned, first bonus, first hourly income.
- **Fun achievements** — 21 playful badges mined from your habits:
  ☕ Caffeine Addict (10 coffee runs/month), 🏋️ Gym Rat, 🚌 City Slicker
  (transit rides), 🥕 Grocery Guru, 🥪 Lunch Legend, 🌅 Early Bird (logging
  before 9:00), 🦉 Night Owl (after 23:00), 🛍️ Weekend Warrior, 🪙 Micro
  Spender, 💎 Big Spender, 📉 Penny Pincher (a month ≥30 % below your
  average), 🌈 Category Explorer (spent in every category), ❤️ Kind Heart,
  🎁 Santa's Helper, ✈️ Jet Setter, 🌍 Globe Trotter (3+ currencies), 🏠
  Home Steady (12 months of housing), 🎭 Hustler (3+ income sources/month),
  🐿️ Squirrel Mode (3 saving months in a row), 🔁 Sub Detective (spotted 3+
  subscriptions), and the meta-badge 🧭 Achievement Hunter (earn any 10).
- **Milestones unlock fun-money rewards**: rewards are granted once, are
  persisted, and add a bonus to next month's fun-money allowance. Bonuses are
  tracked **per month** — a bonus queued for one month is never lost when a
  new milestone is earned for the following one.
- A **budget-adherence streak** counts consecutive months under budget
  (the in-progress month never counts).
- Badge semantics worth knowing: **Squirrel Mode** requires consecutive
  net-positive saving months with no gaps (a skipped month breaks the
  streak); **Penny Pincher** compares last month against the 6 complete
  months before it; **Goal reached** is judged on each goal's current
  balance vs target (withdrawing below target after reaching it retires the
  badge); refunds never count as "micro" spending; **Hustler** credits any
  month with 3+ income sources.

### Notifications & email alerts

- **Budget alerts**: toast (and optional email) when a category budget is
  ≥ 85 % used or exceeded.
- **Bill reminders**: email N days before a recurring bill's due day (N is a
  setting, default 2); templates without a due day use the old "on/after the
  25th" fallback.
- **Loan reminders**: same logic for loan payments.
- **Weekly summary**: every Monday (never skipped), a spending summary in your
  display currency — with an optional AI-written paragraph when an AI provider
  is configured (see the next section).
- Alerts are sent from a background thread (the UI never blocks on SMTP), and
  a "sent" marker is persisted **only after the mail server confirms
  delivery** — failed sends are retried on a later run instead of being
  silently marked sent.
- Your own SMTP account is used; the password is encrypted (Fernet) and the
  STARTTLS connection verifies the mail server's certificate.

### Data, backups & export

- **Export everything**: a zip containing Excel files for expenses, income,
  savings, term deposits, budgets, recurring, big purchases, loans, holdings,
  holding-price history, audit log, settings, household metadata, devices,
  milestones, and sync conflicts — plus individual per-table downloads.
  Credentials are never exported: the settings sheet excludes your SMTP
  password/user and alert email address.
- **Spreadsheet safety**: cells starting with `=`, `+`, `-`, or `@` are
  exported as inert text, so user-entered descriptions can't execute as
  formulas when the file is opened.
- **Backups**: a WAL-safe SQLite snapshot is taken automatically once per day;
  the manual "Back up now" button always takes a fresh, timestamped copy
  (even twice on the same day), writes are atomic, and old backups are pruned
  after 30 days. Backups are **ciphertext** — the database is SQLCipher-
  encrypted at rest, so a backup file is useless without the key.
- **Off-site backups**: Settings → Data can push the encrypted database to a
  **private GitHub repository** automatically (once a day) or on demand — see
  [Backing up to GitHub](#-backing-up-to-github-free).

### ☁️ Backing up to GitHub (free)

The app can upload its **encrypted** database backups to a **private GitHub
repository** — free, off-site, and readable only with your key (which is never
uploaded). Setup takes ~5 minutes:

1. **Create a private repository** (one per household is fine) at
   github.com → *New repository* → name it e.g. `expense-tracker-backup` →
   **Private** → Create. Do not add a README.
2. **Create a fine-grained personal access token**:
   GitHub → *Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → Generate new token*.
   - *Repository access*: **Only select repositories** → your backup repo.
   - *Permissions → Repository permissions → Contents*: **Read and write**.
   - Expiration: your choice (a year is fine; you'll just re-enter a new one).
3. In the app: **Settings → Data → GitHub backup** — paste
   `your-username/expense-tracker-backup` and the token, set the retention
   (days to keep backups, default 14), enable the daily automatic backup,
   and press **Back up to GitHub now** for the first upload.

What happens under the hood:

- the local backup (already SQLCipher ciphertext) is uploaded to
  `backups/YYYY-MM-DD/…` in the repo — **nothing readable ever leaves the PC**;
- files over 50 MB are split into parts (GitHub hard-caps files at 100 MB)
  and a `.manifest.json` with SHA-256 checksums of every part is written
  **last** — a backup folder only becomes restorable once its manifest exists;
- backups older than the retention window are deleted automatically;
- the token is stored Fernet-encrypted in the local database, is **never
  included in exports**, and only the GitHub API ever sees it;
- the daily automatic backup runs in the background on app start (once per
  24 h) and never blocks the UI; the last result is shown in Settings.

**Restoring from GitHub** (after a disk loss / new PC):

```bat
:: list what's in the repo
python github_backup.py list --user your_username

:: download + verify (SHA-256) without touching the live database
python github_backup.py restore 2026-08-16_120000 --user your_username --out C:\restore

:: or restore directly over the live database (stop the app/API first!)
python github_backup.py restore 2026-08-16_120000 --user your_username --replace
```

`restore --replace` refuses to run while WAL files exist (i.e. while the app
is running), keeps the previous database as a `pre_restore_*` copy, and asks
you to restart the app afterwards. If the database itself is unreadable (so
Settings can't be read), point the CLI at the repo with `GH_REPO` and
`GH_TOKEN` environment variables instead of `--user`.

> ⚠️ The **key is not on GitHub**. Also back up `data/.secret_key` separately
> (password manager, USB stick, or paper) — without it, neither the GitHub
> backups nor the local database can ever be opened.

### 🤖 AI assistant (local Gemma / API key)

An **optional** lightweight LLM writes the weekly-summary email paragraph and
the Insights "In short" narrative. Without it, the app uses its built-in
templates — nothing else changes. Configure it in
**Settings → Notifications → AI assistant**.

**Local Gemma (recommended — private, free, runs in < 4 GB VRAM)**

1. The Windows installer already includes the pinned Vulkan runtime. For a
   source install, the local-AI runtime is **optional** and installed
   separately:

   ```bat
   .venv\Scripts\python.exe -m pip install -r requirements-ai.txt
   ```

   (`requirements-ai.txt` pins llama-cpp-python 0.3.34 with the Vulkan wheel
   index.) The rest of the app never needs it — without it, the UI shows an
   actionable "runtime missing" notice instead of failing.
2. Download a GGUF model from HuggingFace (`bartowski`) — or run the helper
   `python tasks\download_model.py`, which downloads the recommended Gemma 3
   1B Q4_K_M GGUF into `data\models\` with resume support:
   - **Gemma 3 1B Q4_K_M** (~0.9 GB — the default recommendation):
     `bartowski/google_gemma-3-1b-it-GGUF` → `google_gemma-3-1b-it-Q4_K_M.gguf`
   - alternative **Gemma 2 2B Q4_K_M** (~1.6 GB):
     `bartowski/google_gemma-2-2b-it-GGUF`
   A source install auto-detects the recommended file at
   `data\models\google_gemma-3-1b-it-Q4_K_M.gguf` (in the repo folder); the
   installed app auto-detects it at
   `%LOCALAPPDATA%\ExpenseTracker\models\google_gemma-3-1b-it-Q4_K_M.gguf`.
   For another model, paste its full `.gguf` path instead.
3. In the app: Settings → Notifications → AI assistant → provider **Local
   Gemma model**. **GPU layers**: `-1` puts everything on the GPU (2 GB VRAM
   is plenty for the 1B model); `0` runs on CPU (a few seconds per summary).
4. Press **Test summary** to verify.

GGUF model weights are never included in the installer.

**External API key**

Two kinds of external providers are supported: any **OpenAI-compatible**
endpoint (OpenRouter, Groq, Together, …) or the **Anthropic Messages API**.
Pick provider **External API**, choose the API kind, set the base URL
(default `https://openrouter.ai/api/v1`), the model name, and the API key.
The key is stored Fernet-encrypted, never exported, and never logged.

What the assistant can do today:

- **Ask your data**: free-form questions answered from a sanitized numeric
  snapshot of your data; follow-up turns keep context. Ambiguous date
  questions ("how much did I spend" with no month) get one **clarifying
  question** instead of a guess, and malformed model output is repaired once
  before you see an error.
- **Insights "In short" and the weekly email paragraph** in plain language.
- **Charts on request**: when a chart helps, the model proposes a spec that is
  **validated against a strict whitelist** (chart type, identifier-only
  fields, your actual rows as data) before anything renders — the model can
  only visualize numbers the app itself computed. Once visible, a chart can be
  explicitly saved as a read-only dashboard panel; the saved recipe contains
  no generated Python, SQL, or HTML.
- **Transient API errors** (429/5xx) are retried with capped exponential
  backoff honoring Retry-After; permanent 4xx failures fall back to the
  built-in template immediately.

Privacy boundary: every outbound prompt passes through one sanitizer that
strips newlines/control characters and caps value sizes — stored data can
never steer the model, and with the local Gemma provider nothing leaves the
machine at all.

Notes:

- Generation uses a strict prompt over **numeric aggregates only** (no raw
  user text), and model output is HTML-escaped before it goes into the email.
  The **Ask your data** chat gets the same treatment: the prompt embeds a
  sanitized snapshot (newlines stripped, values capped) so stored data can
  never steer the model.
- Every failure — missing model, API error, timeout — silently falls back to
  the built-in template, so email sending is never blocked or broken by the
  LLM.

### Phone sync API (experimental — Expo/React Native companion)

🧪 **Experimental.** The sync API (`python api.py`, port 8502) pairs a phone
app with a one-time code (Settings → Sync) and accepts device changes with
conflict detection: records edited on both sides since the last sync are
parked in Settings → Sync for manual resolution (keep device / keep server).

The Sync v4 protocol is security-hardened:

- every change is validated against **per-table field schemas** (protected
  fields, wrong types, and oversized strings are rejected); fields from a later
  app version are stored separately and returned unchanged, and never reach a
  database column;
  creates carrying a derived `*_eur` value without its base amount are
  rejected outright — the server always computes EUR values itself;
- the sync cursor is the device's **server-recorded last-sync time** — a
  client cannot send null/future timestamps to bypass conflict detection;
- compare-and-update runs in **one database transaction** (no race window);
- record ids owned by another account are silently remapped (no cross-account
  existence oracle);
- payloads are capped (500 changes per call, 5,000 snapshot rows);
- pairing codes are cryptographically random, single-use, expire in 10
  minutes, and are rate-limited (5 tries / 10 min / IP); device tokens are
  SHA-256-hashed, expire after 90 days, and are refreshed by use.

The syncable tables are expenses, income, savings, term-deposit accounts,
loans, holdings, recurring templates, trips, and custom dashboards. Budgets remain server-owned because
their integer identifiers are not safe for offline client creation. Every
sync-originated create/update is written to the **audit log** (marked "via
sync"). A standalone offline-first Expo/React Native phone app (under
`mobile/`) uses this contract. It stores its local ledger encrypted, supports
offline edits, and syncs in the foreground when paired and unlocked; it is not
a second desktop database. To build and run it, see
[mobile/README.md](./mobile/README.md).

### Receipt OCR setup

The packaged/default path is RapidOCR with the small PP-OCRv6 model. If the
typed local fallback is needed, the receipt review identifies the fallback
engine. Receipt images stay on the server PC; there is no cloud upload path.
OvisOCR2 remains a loopback adapter for internal/benchmark use and
is not selectable in the receipt UI.

### 🤖 AI assistant access (OpenClaw / MCP)

The app ships an **MCP server** (`mcp_server.py`) so a local AI assistant —
[OpenClaw](https://docs.openclaw.ai/tools/mcp) or any MCP client — can read
your finances and log entries for you. It talks to the same encrypted
database the app uses, so nothing is duplicated.

Exposed tools:

| Tool | What it does |
|---|---|
| `expense_summary` | Month's spending, income, net, budget usage, top category, fun money |
| `list_expenses` / `search_expenses` | Expenses by month / free-text search |
| `list_income`, `list_budgets` | Income entries and category budgets |
| `list_savings_goals` | Goal balances, targets, term deposits |
| `list_recurring_bills`, `list_loans` | Bills and loans |
| `get_milestones` | Earned gamification badges |
| `get_insights` | Month-over-month trends, unusual expenses, budget burn-down, and an optional AI narrative |
| `ask_data` | Free-form question answered over your data by the AI assistant (read-only) |
| `add_expense`, `add_income` | **Writes** — validated, audit-logged ("via mcp"), instantly visible in the app |

When an AI provider is configured, `get_insights` adds a plain-text `narrative`.
If the provider is off or generation fails, the existing structured metrics are
still returned unchanged.

Connect it to OpenClaw (run once):

```bat
openclaw mcp add expense-tracker ^
  --command C:\path\to\Expense-Tracker-Consumer-Edition\.venv\Scripts\python.exe ^
  --arg C:\path\to\Expense-Tracker-Consumer-Edition\mcp_server.py ^
  --cwd C:\path\to\Expense-Tracker-Consumer-Edition
openclaw mcp doctor expense-tracker --probe
```

(Equivalently: Settings → MCP → *Add server* in the OpenClaw Control UI, or
a `mcp.servers.expense-tracker` entry in the OpenClaw config with
`command`/`args`/`cwd` and `transport: "stdio"`.)

Notes:

- The server targets one account: `EXPENSE_TRACKER_MCP_USERNAME`, or the
  first-created account when unset.
- Writes bump the shared cache revision, so open browser sessions pick them
  up on their next refresh; every write lands in the audit log with its
  MCP origin.
- Stdio mode (the default, and the OpenClaw setup above) trusts the local
  machine only. An optional HTTP mode (`python mcp_server.py --http`, port
  8510) is **bound to 127.0.0.1 with no authentication** — enable it only for
  a remote OpenClaw Gateway when you trust every local process, and restrict
  the write tools with OpenClaw's tool policies.

---

## 🧠 How the ML models work

Every model runs **on the server** (the phone only renders results), so they
work identically on any device, including budget Android phones. All models
are local to your data, degrade gracefully, and never block the UI.

### 1. Next-month spending forecast (tested candidates, ETS)

- **What it does:** predicts next month's total spending (and per-category
  totals) from your own expense history.
- **Algorithm:** the app compares simple candidates on your own past months:
  last month, 3-month mean, 6-month mean, weighted average (EWMA), ETS
  (`statsmodels` Exponential Smoothing with an additive trend), and a version
  that uses your recurring bills. Last month is the baseline. Another candidate
  wins only if its mean absolute error (MAE) is at least 5 % lower, over at
  least 3 test months. The totals per category always use ETS.
- **Data rules:** it requires **6 elapsed calendar months** of history, and
  the months must be **contiguous** — a missing month means the model refuses
  to guess instead of interpolating spending that never happened (sparse
  multi-year purchases do *not* become artificial continuous spending).
- **Intervals:** ETS reports a band from its residuals. The other candidates
  use ±1.28 × MAE (about 80 %, and never less than ±10 %), or ±20 % with fewer
  than 3 test months.
- **Fallback:** with too little or gappy history, the page uses the period
  average or the 7-day burn rate instead, and labels the result accordingly.

### 2. Anomaly detection (Isolation Forest)

- **What it does:** flags unusual transactions for review on the Insights
  page.
- **Algorithm:** scikit-learn `IsolationForest` (contamination 5 %, fixed
  random seed for reproducibility) over standardized features of each expense:
  the EUR amount and its ratio to your usual amounts (overall, in the category,
  at the merchant), how often and how recently you used the merchant, and the
  date.
- **Explanation:** each flagged row is annotated with how many times larger it
  is than the **median amount of its own category** (e.g. "6.2× your usual
  groceries"), so the flag is explainable rather than a black box.
- **Data rules:** needs at least 20 expenses; smaller histories return nothing.

### 3. Learned expense categorizer (TF-IDF + Logistic Regression)

- **What it does:** suggests a category for a merchant description in bank
  import and receipt OCR, learned **from your own labelled expenses only**.
- **Algorithm:** TF-IDF features (words, 2-word groups, and groups of 3 to 5
  characters) fed to a multinomial Logistic Regression.
- **Training:** on demand, from your expense descriptions and the categories
  you (or the app) assigned. It needs at least 10 rows across at least 2
  categories; below that it stays silent and the keyword map is used.
- **Per-user isolation:** one model per account — training data never leaks
  between users.
- **Freshness:** the model is cached per
  `(user, model version, dataset fingerprint)`. Any correction, addition, or
  deletion of an expense changes the fingerprint and trains a new candidate.
  The active version keeps the expenses it was trained on in the database, so it
  gives the same suggestions until you activate another version. Account deletion
  clears the cache. A version activated before this was added can need one more
  activation of the newest candidate.
- **Precedence:** classifier → keyword map → manual review. You always see and
  can change the suggestion before anything is saved.
- **Telemetry (measurement-first):** every suggestion records its source
  (classifier/keywords), confidence, model version, normalized merchant, and
  whether you accepted or corrected it — the basis for measuring the
  correction rate.

### Model versions you control (Settings → ML)

The categorizer follows a **candidate → review → active** lifecycle, and the
ML tab shows exactly one of these states:

- **Empty**: no model yet — the tab explains that training starts
  automatically once enough labelled expenses exist and that keyword rules
  handle suggestions until then.
- **Candidate awaiting review**: an evaluated version exists but is not live.
  You see its metrics (accuracy formatted as %) and choose **Activate** or
  **Discard**. Training never activates anything by itself.
- **Active**: the live version with its metrics; if your data changed since
  it was trained, the tab says so ("your data changed since training"). A new
  automatic training run registers a **new candidate**. Until you activate it,
  the active version keeps giving suggestions. **Deactivate** turns suggestions off
  without deleting anything; **Discard** removes one non-active candidate
  only. Every activate/deactivate/discard is audited.

### 4. Monthly spending-pattern clustering (KMeans)

- Groups your past months by their category-mix similarity (KMeans on the
  category composition of each month) and describes the current month's
  cluster with its dominant categories, e.g. "this month looks like your
  travel-heavy months". Requires enough monthly history; otherwise it reports
  "not enough data".

### 5. Subscription detection (rule-based)

- Finds `(description, amount)` pairs that repeat with an **average gap of
  25–35 days across at least 3 months** — a simple, explainable monthly-bill
  detector — and offers one-click "add to Recurring".

### 6. Budget suggestions

- Suggests per-category budgets from your history: the recent 6-month average
  per category plus its linear trend (one step ahead), for categories with at
  least 3 months of data — a starting point you can edit.

### ML principles

- **No cloud processing, no cross-user training, no LLM "financial advice".**
  All models train on the server from your data alone.
- Everything is **server-side and lazy**: models train only when there is
  enough data, run quickly on one machine, and fall back to transparent
  rule-based behaviour otherwise.
- Receipt images are processed in memory and never stored.

---

## Currency model

All amounts are stored in EUR plus the **original** amount and currency, and a
per-currency rate table (Settings → Currency, or the quick RSD control in the
sidebar). Because the original amount is preserved, changing rates later never
rewrites your history.

**Live rates:** on login, exchange rates refresh automatically from free public
APIs (ECB via frankfurter.app, with open.er-api.com covering RSD/BAM) whenever
the stored rates are older than 3 days. If the network is unavailable, the last
known rates are kept untouched — you can also refresh manually or edit rates by
hand in Settings → Currency.

**Rate validation:** zero, negative, and non-finite rates are rejected at
entry and ignored if found in stored settings — a zero rate can never be
silently interpreted as a 1:1 conversion.

## Security notes

- **The whole database is encrypted at rest** (SQLCipher 4, AES-256). The key
  is derived from the master secret in `data/.secret_key` (or
  `EXPENSE_TRACKER_DB_KEY` / the `encryption_key` Streamlit secret). An
  existing plaintext database is migrated automatically on first start, with
  verification and crash-safe rollback. **Back up `data/.secret_key`
  separately** — without it the database, the backups, the SMTP password, and
  the GitHub token are all unreadable. (`DATABASE_URL`/PostgreSQL hosts are
  out of scope: encrypt the volume instead.)
- Passwords are never stored in plaintext: logins are bcrypt-hashed, the SMTP
  password, the GitHub backup token, and the AI API key are Fernet-encrypted
  with the same master key (and none of them are ever included in exports).
- **Backups are ciphertext** — local `data/backups/` files and GitHub uploads
  contain no readable data, and the key is never included.
- The phone sync uses HTTPS. The pairing QR code holds the fingerprint of the
  PC's self-signed certificate, and the phone accepts no other certificate.
- Browser traffic on the LAN is plain HTTP by default (suitable for a trusted
  home network). For encrypted traffic, set `EXPENSE_TRACKER_TLS=1` — the
  launchers then serve the app over HTTPS with the same certificate.
  (The certificate is self-signed, so trust it once in each browser. When you later host publicly, terminate TLS with a real certificate at the reverse
  proxy instead.)
- SMTP STARTTLS verifies the mail server's certificate and hostname by default.
- Device tokens are stored hashed (SHA-256), expire after 90 days without use,
  and pairing codes are single-use, 10-minute, rate-limited (5 tries / 10 min).
- Spreadsheet exports escape formula-like cells (=, +, -, @) so user-entered
  text can't execute when the file is opened.
- Anyone on your network can create an account while registration is open.
  When hosting publicly, set `ALLOW_REGISTRATION=false` (env var or
  `st.secrets`) — the Docker Compose default is already `false`, and the
  Streamlit port is bound to loopback with Caddy as the only public endpoint.
- Login attempts are throttled (5 per minute for each username).
- The sync API is schema-validated and conflict-protected (see the sync
  section above).

## Configuration

| Variable | Meaning | Default |
|---|---|---|
| `ALLOW_REGISTRATION` | `false` hides the create-account tab | `true` (app) / `false` (Docker) |
| `DATABASE_URL` | SQLAlchemy URL (e.g. PostgreSQL) | SQLite `data/expense_tracker.db` |
| `DB_PATH` / `BACKUP_DIR` | SQLite file / backup location overrides (used by tests) | `data/…` |
| `EXPENSE_TRACKER_DB_KEY` | Master secret override (64 hex chars, a base64 key, or a passphrase — hashed) | `data/.secret_key` |
| `EXPENSE_TRACKER_NO_ENCRYPT` | `1` disables SQLCipher (escape hatch; encryption is the default) | unset (encrypted) |
| `EXPENSE_TRACKER_MCP_USERNAME` | Account the MCP server reads/writes | first-created account |
| `EXPENSE_TRACKER_TLS` | `1` serves the app over HTTPS too (self-signed cert) and advertises `https://` LAN URLs; `0` serves the phone sync API over plain HTTP | unset (app HTTP, sync API HTTPS) |
| `EXPENSE_TRACKER_DATA_DIR` | Folder for the database, key, certificates, backups and models | `data/` from source; `%LOCALAPPDATA%\ExpenseTracker` for the launcher and the installed app |
| `EXPENSE_TRACKER_API_PORT` | Port of the phone sync API (older name: `EXPENSE_TRACKER_SYNC_PORT`) | 8502 |
| `STREAMLIT_SERVER_PORT` | Streamlit port | 8501 |

## Project structure

```
app.py, app_pages/      # browser app (Streamlit): entry, sidebar, pages
auth.py, onboarding.py  # login/registration, first-run wizard
desktop_ui/             # new desktop app: React pages, unit and browser tests
server/desktop/         # its local API (sessions, CSRF, one module per page)
launcher.py             # Windows start: browser app, or --desktop
mobile/                 # phone app (Expo/React Native) and its shared core
api.py, sync_core.py    # phone sync API (port 8502) and sync protocol v4
protocol/               # API contracts and golden files shared by PC and phone
services/               # all writes and shared reads (atomic, audited)
domain/                 # money, periods, categories, validation, API errors
infra/, ui/             # network and export helpers; shared Streamlit parts
db.py, queries.py       # models, migrations, backups; cached readers
crypto.py               # master key: SQLCipher key + Fernet field encryption
finance.py              # loan amortization + portfolio math
forecasting.py, ml/     # forecast, anomalies, categorizer; model versions
ai/, llm.py             # assistant: router, providers, safety, charts
insights.py             # Insights page of the browser app
gamification.py         # milestones, streaks, badges, fun-money rewards
notifications.py        # email alerts/reminders/weekly summary
ingestion/, ocr.py      # receipt OCR (RapidOCR, Tesseract as fallback)
bank_import.py, pdf_import.py  # bank statements (CSV and PDF)
market_data.py, rates.py       # price and exchange-rate refresh
mcp_server.py           # MCP server for AI assistants (stdio or local HTTP)
github_backup.py        # encrypted backups to GitHub + restore CLI
make_cert.py            # self-signed certificate generator
run_server.bat/.ps1     # start the browser app + sync API (HTTP by default)
build_exe.bat, ExpenseTracker.spec, installer.iss  # Windows package
compose.yaml, Caddyfile, Dockerfile                # server deployment
tests/, tools/          # Python tests; golden-file and test helpers
```

## Running tests

```bat
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests -q

:: desktop app
cd desktop_ui
npm ci
npm run typecheck
npm run test
npm run build
npx playwright install chromium
npm run e2e

:: phone app (types and shared core, no device)
cd ..\mobile
npm ci
npm run test
```

The browser tests use the Python in `.venv`; set `E2E_PYTHON` to use another
one. Use Node 26.7.0 as CI does: with Node 22 one phone test differs in the last
digit. The latest results are in
[IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md).

Run pytest scoped to the `tests` directory — a bare `pytest` from the repo
root fails on sandbox/temp directories.

The Python suite (2,400+ checks) covers the currency engine, the canonical savings/
loan/purchase money commands (posted balances, daily accrual with monthly
posting, early-withdrawal policy, atomic multi-item receipt saves), loan
amortization edge cases (including interest booked when payments are applied
before their due date), backups, notifications, bank import, PDF parsing,
forecast/anomaly/categorizer behaviour plus the ML candidate/active state
machine, OCR line-item extraction and reconciliation, the AI assistant stack
(sanitizer boundary, router, retries, chart-spec validation, mocked
providers), portfolio snapshots, budget scoping, entry editing (including the
"edits never rewrite history" guarantees), the sync protocol and API
(pairing, throttling, cursors, conflicts, derived-EUR rejection),
formula-injection safety, cache invalidation, gamification achievements,
database encryption (creation, plaintext→ciphertext migration, wrong keys,
encrypted backups), GitHub backups (chunking, checksums, retention, error
paths — with mocked HTTP), the MCP tools, the optional LLM layer, plus
Streamlit AppTest smoke tests that run every page. Tests use a throwaway
database and never touch `data/expense_tracker.db`.

## Hosting later (VPS / server)

The data layer is SQLAlchemy, so SQLite → PostgreSQL is configuration, not code:

```bash
docker compose up -d --build        # SQLite in a named volume; app on loopback,
                                    # Caddy is the only public endpoint
```

```bash
# or with PostgreSQL:
export DATABASE_URL=postgresql+psycopg2://user:pass@host:5432/expenses
export ALLOW_REGISTRATION=false
pip install psycopg2-binary
streamlit run app.py --server.address 0.0.0.0
```

Compose starts with `ALLOW_REGISTRATION=false`, so nobody can create an account,
you included. Before you open the ports to the internet, start once with
`ALLOW_REGISTRATION=true docker compose up -d`, create your account on
`http://localhost:8501` of the server, and then start it again without the
variable. Set your domain in `Caddyfile` first. The compose file does not run the
phone sync API.

For a public deployment, terminate HTTPS with a reverse proxy (Caddy, nginx,
Cloudflare Tunnel) and disable open registration as above.

## Roadmap

Active work is tracked in Linear, not here. The next steps are:

- **Desktop app as the default** — after the open points in
  [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md), a test of the Windows
  package (NJO-17) and a release decision (NJO-19).
- **Phone app** — a test on a physical phone (NJO-18).
- **OCR** — an optional document model must first pass the
  [receipt benchmark](./reports/ocr-model-evaluation.md).
- **LLM ideas (the engine is in place)** — anomaly explanations in words and
  OCR/bank-import merchant & category normalization when the trained
  classifier is unsure. Insights/MCP narratives and the ask-your-data chat
  are shipped — see the Feature guide.

Shipped recently: SQLCipher database encryption with automatic migration,
encrypted GitHub backups with a restore CLI, the OpenClaw/MCP assistant
integration, the optional local-Gemma/API assistant (weekly emails, Insights
narrative, MCP Insights narrative, and the ask-your-data chat), dedicated Budgets and
Rewards & badges pages, user-created custom milestones with fun-money rewards,
category-grouped ordered commitments/wishlists, automatic income-based hourly
rates, loan early-repayment surcharge tracking, and reliability hardening
(recurring dialogs, error boundaries on all DB sinks, multi-write atomicity,
double-submit guards, atomic JSON settings merges, budget-scope correction,
and NaN/FK guards).

Also new in this cycle: posted savings balances with daily accrual and
monthly interest posting plus an explicit early-withdrawal policy; term
deposits nested under goals with end-of-term payout; funding-linked atomic
wishlist buy/refund; loan archive/reopen; a hardened AI assistant (router +
orchestrator, three provider kinds, output sanitizer boundary, validated
charts, clarifying questions); receipt line-item review with reconciliation;
and explicit ML candidate/active model
states with audited activation.

Also shipped for v1.0: reversible agent mutations (undo/redo/confirm cards,
threshold + rate-cap guard rails, audit 'via agent' filter), email order
staging with an optional on-demand IMAP poller, FIFO portfolio sells, the
trip planner, recurring income templates, the Gemini provider, household
owner administration with per-area sharing preferences, the user-editable
effective taxonomy across every surface, and the unified UI kit.

## Documentation map

| Question | Document |
|---|---|
| Install, start, use, test | this README |
| Rules that never change | [AGENTS.md](./AGENTS.md) |
| Why it is built this way | [DECISIONS.md](./DECISIONS.md) |
| What works, with evidence, and what is open | [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) |
| Active tasks | the "Expense Tracker" project in Linear (`NJO-` numbers) |
| Phone app and sync rules | [mobile/README.md](./mobile/README.md), [mobile/sync-transport.md](./mobile/sync-transport.md) |
| Code guide for AI agents | [agent instructions/README.md](./agent%20instructions/README.md) |

These files are kept as history and are not updated: [STATE.md](./STATE.md)
(work log to October 2026), [plan.md](./plan.md) (improvement items 12 to 27),
[research.md](./research.md), [PROMPT.md](./PROMPT.md), `.zcode/plans/`, `qa/`,
and [reports/](./reports/ocr-model-evaluation.md).

## Agent Knowledge System

AI agents start at [`agent instructions/README.md`](./agent%20instructions/README.md) — the coordinator router for 19 domain docs (8 subsystems + 4 architecture docs) that map the codebase, dependency graph, execution flows, and invariants (G1–G13). See [`agent instructions/`](./agent%20instructions/) for shell/auth, persistence/crypto/caching, currency/taxonomy, ledger/recurring/audit, planning/wealth, ingestion, intelligence, and connectivity surfaces.

## QA Bug Map

Validated swarm campaign: 36 candidates across 8 domains -> 19 CONFIRMED + 1 HIGH-CONFIDENCE + 6 SUSPECTED + 10 NOT-A-BUG, 6 systemic patterns (P1-P6), 6 integration-distinct. See [`qa/reports/final-qa-bug-map.md`](./qa/reports/final-qa-bug-map.md) and [`qa/registry-findings.json`](./qa/registry-findings.json).

Follow-up re-validation (2026-08-20): the 6 SUSPECTED + 4 leads were adversarially re-validated -> 4 confirmed (T2-002 transient RETURNING, T7-005 caption docs-only, LEAD-001 isolated _eur, LEAD-003 US thousands 1,200->1.2), 6 closed NOT-A-BUG. See [`qa/reports/follow-up-qa-cycle.md`](./qa/reports/follow-up-qa-cycle.md) and [`qa/new-leads.json`](./qa/new-leads.json) (now VALIDATED).

## Remediation Dossier

Fixes for 26 authorized findings (20 CONFIRMED/HIGH-CONFIDENCE + 6 integration-distinct) are tracked in [`qa/reports/remediation-report.md`](./qa/reports/remediation-report.md) with `qa/registry-findings.json` (per-ID status) and `qa/new-leads.json` (now VALIDATED, 2 promoted: LEAD-001 isolated _eur CREATE, LEAD-003 US thousands guard). All patches preserve QA IDs; see the Remediation Dossier for per-fix validation and memory reconciliation. Source of truth is code; `agent instructions/` is synchronized Type A after each patch. Next hardening backlog: LEAD-001/003 (backlog), T7-005 caption (1 line), T2-002 ORDER BY (optional).
