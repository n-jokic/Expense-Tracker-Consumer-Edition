# IMPLEMENTATION_STATUS.md — objective progress ledger

> **Post-incident reconstruction (2026-09-08).** The original ledger was lost in the
> 2026-09-07 external deletion event and existed in no recoverable source. This file
> was rewritten by the coordinator from session records; per-slice detail rows from
> the pre-incident ledger are summarized, not reproduced verbatim. Git history for
> the program's commits (S1…5D) was also lost (never pushed); the restored tree
> carries the work as two restoration commits (`03d7206`, `5b2e3b8`) on `restore/main`
> over origin `9b84441`. `restore/main` is on GitHub since 2026-12-27.

Legend: `verified` (runtime evidence) · `partial` (gaps listed) · `unverified` · `missing`

## Phone conflict retry (2027-01-02)

The sync conflict service owns the choice, data revision and replay response in
one transaction. A phone retries a choice with the same key for the conflict
revision it saw. Earlier clients can omit the key and continue using the
existing last-sync fallback when they also omit the revision.

Windows verification on the slice based on 76962ebe passed 83 focused Python
checks covering phone and desktop conflict resolution and golden fixtures.
Mobile typecheck and all 230 core and parity tests passed.

## UI redesign verification (2026-12-29, integrated with restore/main at eb8c4c1)

The desktop shell, Home, Activity, Plan, Wealth, Insights and Settings share
the updated layout. The daily spending chart uses the read-only authenticated
`GET /api/web/v1/insights/daily` aggregate. Desktop typecheck and build passed,
with a bundle size warning. Vitest passed 379 tests and Playwright passed
54 in an isolated run. The populated desktop
walkthrough also passed. The focused desktop API, Home and Insights suites
passed 98 tests. Full backend regression remains unverified on this branch.

Mobile typecheck and all 173 tests passed. The installed x86_64 APK matched
the release build (SHA-256 `d5f62a97daa7232d28ef478ca5bebc0f00a3c6bf9ba721077d7b31f2cf38d648`).
Checked all six screens on ExpenseTracker_API_36 (Android 16, Pixel 6)
with a synthetic offline profile. Verified chart inspection by day and month,
category drilldown into filtered history, entry navigation, edit
sheet cancellation and dark Home and Insights. Plan showed €925 liquid plus
€520 in terms. Wealth included €310 of investments for €1,755 in assets.
Pairing, live sync, biometric authentication and physical devices were
outside this visual check. No sync or persistence changes.

Desktop and emulator captures are in [docs/ui-redesign](docs/ui-redesign).
The integration preserves the upstream period labels, Settings focus behavior,
mobile currency handling and navigation from Insights to Activity.

## Sync cursor authorization (2027-01-02)

The sync service repairs future cursors after device authentication and reads
the corrected last and issued cursors before accepting edits or paging a
snapshot. Windows verification passed 175 API, sync, protocol and golden
checks, including invalid tokens on cold and warm starts and legacy sync
after a clock correction.

## Current state (2026-12-29, commit b31247f)

This section replaces the earlier list of open items. The dated sections below are
records: their results belong to the commit they name.

- **Default app:** the React desktop app (ADR-034). The Streamlit app is removed on
  purpose and has no fallback (ADR-035).
- **`main`:** the owner approved the merge of `restore/main` into `main` on
  2026-12-28. On 2026-12-29, c5f4143 was merged as faaf4c2 ([PR 74](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/74)).
  There is no GitHub release, no new tag and no published installer. A later merge into `main` needs a new approval.
- **After that merge:** PRs 76 to 83 are only in `restore/main`.
- **CI for c5f4143:** passed, [Python and desktop](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/actions/runs/52419227049) and
  [mobile](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/actions/runs/52419227023).

These points are open for the release. All other active tasks are in Linear.

| Item | Ticket |
|---|---|
| Final release check: build the installer from the version in `main`, then check start, one phone sync and the totals on Windows | NJO-19 |
| Backup, restore and upgrade in the installed Windows app | NJO-78 |
| Full test on a physical phone and between two devices | NJO-18 |

### Windows package: what was checked

| Check | Result |
|---|---|
| `build_exe.bat` on a Windows PC with Inno Setup 6.7.3 | passed with both smoke checks, and made the installer ([PR 71](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/71)) |
| Install and start | the owner reported on 2026-12-28 that both work. The commit and the file hash were not recorded |
| Backup, restore and upgrade in the installed app | **not checked** (NJO-78). NJO-17 is Done, but it has no result for them |
| Complete database file after a normal close (NJO-79, [PR 73](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/73)) | passed on Linux, with a script in place of the window. **Not checked** on Windows. A crash can still leave a `-wal` file |

### Android phone: what was checked

The owner reported two checks on a physical phone, both on 2026-12-28. The phone
model, the Android version and the file hashes were not recorded.

| Check | Result |
|---|---|
| Pair with the QR code and sync over HTTPS, release build with [PR 60](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/60) | the owner reported that it works (also in [PR 62](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/62)) |
| Install and use the redesigned app of [PR 69](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/69) | the owner reported that it works. No single steps were recorded |
| The new pairing that [PR 64](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/64) asks for (NJO-76), and a sync after it | **no recorded result** |
| Phone changes after PR 69: category budgets (NJO-77), and NJO-83, 85, 86, 93, 94, 96, 97, 102 and 111 | **not checked** on a phone |
| Encrypted storage and lock after a restart, offline edits, lost connection, conflicts, deletions, equal data on both devices | **not checked** on a phone (NJO-18) |

## Evidence baseline (2026-12-28, commit 2e49be3)

Run in a new clone on Linux with Python 3.12.3 and Node 26.7.0, with the steps
of README.md:

| Check | Result |
|---|---|
| `pytest tests` (three parts at the same time) | 2,440 passed, 8 skipped, 0 failed |
| `desktop_ui`: typecheck, unit tests, build | clean, 304 passed, built |
| `desktop_ui`: browser tests | 19 passed |
| `mobile`: types and core tests | 76 passed |
| `mobile`: `expo export` and `expo prebuild` for Android | both finish, SQLCipher is switched on in the project |
| Browser app and sync API from source | both start and answer their health check |
| `launcher.py --smoke`, `--ocr-smoke` | both pass |
| `launcher.py --desktop` | the servers start. No window, because the test machine has no display toolkit |

Skipped: 6 need Tesseract, 1 needs a PyInstaller build, 1 is for Windows only.
CI runs the same suites on Windows for each pull request.

**Not proven here:** `run_server.bat`/`.ps1`, `build_exe.bat`, the installer and
the desktop window (NJO-17), the Docker setup, a physical phone (NJO-18), and
real AI, mail, GitHub backup and price services. Later checks of the Windows app and
the phone are in "Current state".

## NJO-15: security and regression check (2026-12-28, commit d0cfeed)

All results are from `d0cfeed9ca5c327f455fa1d86bb69cf2c9a055c0`, which holds
PRs 1 to 60. Local runs: Linux, Python 3.12, Node 26.7.0.

| Check | Result |
|---|---|
| Golden fixtures (`tests/test_golden_fixtures.py`) | 27 passed |
| All other Python tests (four parts at the same time) | 2,556 passed, 8 skipped, 0 failed |
| The 6 skipped receipt tests, again with Tesseract 5.3.4 | passed |
| `desktop_ui`: typecheck, unit tests, build | clean, 327 passed, built |
| `desktop_ui`: browser tests | 23 passed |
| `mobile`: types and core tests | 77 passed |
| CI on Windows | [Python and desktop](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/actions/runs/52281160707), [mobile](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/actions/runs/52281160651) |

Two tests did not run on Linux: `test_ml_artifacts.py:137` is for Windows only
and runs in CI; `test_launcher_smoke.py:47` needs a PyInstaller build (NJO-17).

Security checks, with two users and invented data:

| Check | Result |
|---|---|
| Desktop routes (176) | 120 need the session and the CSRF token, 48 only read and need the session. The other 8 are the health check, the sign-in and sign-up routes, and the answers for unknown addresses |
| No session, no CSRF token, or a phone token on the desktop API | refused on every route that needs a session |
| User B with the ids and the current revisions of user A, on desktop and phone routes | no data of A shown or changed |
| Stored passwords, tokens and keys | not in any answer or export |
| Routes that need a revision (`If-Match`) | without it, nothing is written; a stale revision gets 409 on the budget and savings actions of PR 59 |
| Eight equal requests at the same time | one write |
| Wrong and extreme values in every field of 156 operations | no 500; every error has the standard form |
| AI on desktop Ask | a model only offers a change; the user's confirmation sends it to the normal route |
| Phone sync over HTTPS | TLS 1.2 and 1.3 only, no answer over HTTP, the pairing code carries the fingerprint of the served certificate |

Fixed during this check: PRs 41, 42, 43, 47, 50 and 59. No Critical or Required
finding is open. NJO-76 (Optional) is open. (Later: fixed by [PR 64](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/64).)

Not checked: a physical phone (NJO-18), the Windows package (NJO-17), and real
AI, mail, GitHub backup and price services. Later checks of the Windows app and the
phone are in "Current state".

## Earlier baseline (2026-09-08, post-restoration)

- `.venv\Scripts\python.exe -m pytest tests -q` → **1,525 passed / 0 failed / 3 skipped**
  (~206s). Skips: `test_launcher_smoke` (no PyInstaller build — env-gated),
  `test_ml_artifacts.py:363,378` (symlink-env, benign, pre-existing).
- `cd desktop_ui && npm run typecheck` clean; `npm test` **101 passed**;
  `npx playwright test` **5 passed** (activity, import, home, plan, savings).
- Pre-incident baseline was 1,593/0/2. The **67-test gap = 8 test files** that existed
  only in the two lost unpushed scaffold commits and in no recoverable source:
  `tests/test_2_foundation_schema.py`, `test_desktop_dashboard.py`,
  `test_desktop_dashboard_definition.py`, `test_desktop_dashboard_drafts.py`,
  `test_desktop_household.py`, `test_desktop_insights.py`, `test_desktop_travel.py`,
  `test_desktop_wealth.py`. Regenerate as slices when their surfaces come up.
- Restoration verification: test-verifier PASS (claims reproduced + 55 money-safety
  probes); code-reviewer "No Critical or Required findings"; independent bytecode
  re-verification 1.000 for all salvaged root-module pycs.

## Removal of the Streamlit app (NJO-19, 2026-12-28)

Rule: a legacy component may be deleted only after this ledger marks it
deletion-safe with evidence (AGENTS.md). The owner decided on 2026-12-28 that the
desktop app replaces the browser app without a fallback.

| Legacy part | Replacement | Evidence |
|---|---|---|
| 19 pages of `app_pages/` | the routes in the ledger and the coverage tables below | deletion-safe = **yes**: each action has a "yes" or a listed deliberate difference |
| `onboarding.py`, sign-in and sign-up forms | `/session/*`, `CreateAccountPage`, `SetupPage` | NJO-48, 49 |
| Start of `app.py`: backup, GitHub backup, emails, milestones | `services/daily_jobs.py`, every hour | `tests/test_desktop_data.py`, `tests/test_desktop_rewards_actions.py`, NJO-14 |
| Start of `app.py`: exchange rates older than 3 days | `services/daily_jobs.py`; was missing until this change | `tests/test_desktop_data.py` |
| Start of `app.py`: price refresh | after the desktop sign-in | `server/desktop/app.py` |
| Opening the app in a browser of another device; server hosting | none, removed on purpose | ADR-035 |

Checked on Linux in a new environment without Streamlit: `pytest tests` in four
parts 2,440 passed, 8 skipped, 0 failed; `desktop_ui` typecheck, unit tests and build
clean, 23 browser tests passed. A data folder made and opened by the old app at a13834d
was then opened with `launcher.py`: all rows and settings are equal, the key and the
certificate are the same files, and the folded parts of Home, the category order of the
bills, the one-tap buttons and the allocation rules still apply. Its phone must pair
once more (NJO-76). The desktop window on Windows, `run_server.bat` and the package are
not proven (NJO-17). For later checks on Windows, see "Current state".

## Parity ledger (legacy Streamlit → new frontend)

Legacy inventory: 19 modules in `app_pages/`, removed on 2026-12-28. All rows
deletion-safe = **yes**, see "Removal of the Streamlit app". "The legacy page" below
means the removed one. Some tests named as evidence compared with the running legacy
page; they now hold the numbers of that page as fixed values.
Post-restoration caveat: legacy pages were recovered from session-DB reads. Marks
with a ticket number (@NJO-…) were checked in December 2026. Marks such as 5A, 5D
or G2 are from the reviews of September and October 2026.

| Legacy capability | New equivalent | Status |
|---|---|---|
| Dashboard (KPIs, attention, recent, charts) | Home route `/` | KPIs/attention/recent + charts (5B); periods, household view, one-tap logging and saved charts @NJO-14 |
| Log expense | Activity route `/activity` | near-full (5A, NJO-44: coverage table below) |
| Bank import view | Import route `/import` (5A e2e-proven); date, amount and currency can be edited in the review, and the format help is shown @NJO-14. PDF review reports rows omitted by the original-currency amount limit @NJO-150 | ✅ |
| Budgets | Plan route `/plan` (5C mutations) | all actions @NJO-46 (coverage table below) |
| Savings | Plan route savings section (5D complete incl. verified rework) + terms & interest (5E complete: open/settle/archive/restore + monthly interest post; PlanPage term section; terms e2e) | goal, entry and term edits, trash, projections and charts @NJO-14 (coverage table below) |
| Recurring/loans/big purchases | Plan route | all actions @NJO-13 (coverage tables below) |
| Travel | `/travel` | all actions @NJO-45 (coverage table below) |
| Portfolio+terms / Insights+forecast / Household / Settings+AI | respective routes | Portfolio+terms = wealth @G1 (Option A), portfolio actions @NJO-14 (coverage table below), a holding without an exchange rate counts at cost and is marked @NJO-143; Insights @G6, all forecast actions @NJO-47 and the rest of the insights page @NJO-52 (coverage tables below); Household = full mutations @G2 (share prefs owner-only household-level, join-switch pinned; CAS waived decision 9); Settings = currency/rates/display-name @G3 (secrets-safe allowlist; If-Match since NJO-10, see #54), names the built-in rates in use @NJO-143, the AI assistant settings (Wave 8-B @4149759) and the other tabs of the legacy page @NJO-14 (coverage tables below); ML versions (Wave 8-A @cda111f): activate or discard any version from the history @NJO-14 |
| ask, audit_log, rewards, log_income | ask @NJO-11 (`/ask`: read-only answers, budget proposals with idempotent, revision-checked apply; charts, saving a chart to Home, chat history and changes that the model offers and the user confirms @NJO-14, see below); audit_log @G4 (GET /audit-log + AuditLogPage); rewards @G5 (GET /rewards + RewardsPage; writes @NJO-14); log_income @NJO-12 (`/income`: log, edit, delete, undo, fixed salary, raises, income cards, auto-allocation rules; idempotent and revision-checked; totals compared with the legacy page in `tests/test_desktop_income.py`; xlsx export and type filter @NJO-14; phone sync of income rows checked through the sync API, not on a physical phone) | audit_log ✅; rewards ✅ (Optionals #55); ask ✅; log_income ✅, a physical phone is not proven |
| Dashboards (new 2.0 capability) | `/dashboards` full CRUD | never a deletion basis |

### Wave 8: AI and model settings

Evidence: `tests/test_desktop_settings_ai.py`, `tests/test_desktop_ml.py`,
`SettingsPage.test.tsx`, browser run `desktop_ui/e2e/settings.e2e.ts`. Not
proven: a real API key and a real local model.

| Legacy action (`app_pages/settings_ai.py`, `app_pages/settings.py` ML tab) | Desktop Settings |
|---|---|
| Choose the provider: off, local model, or API (OpenAI-compatible, Anthropic, Gemini) | yes |
| Model file and GPU layers, or address, model and key | yes. The key is write-only |
| Test summary, with a notice of what is sent | yes |
| See the model versions with their metrics | yes |
| Activate, deactivate, discard a version | yes, revision-checked @NJO-9. An activated version keeps serving after new expenses @NJO-62. A version is tested on the newest 20 % of the expenses; when it is untested or never reaches 95 % correct, the keywords choose and the page says so @NJO-141. New versions are trained by the daily jobs, no longer by a bank import preview or a suggestion @NJO-142. A discarded version does not come back until the expenses change @NJO-162. When an active version from before NJO-62 cannot answer any more, the page says so and what the user can do @NJO-167. The page suggests only a version that can answer @NJO-170, and Home uses the same rule (`ml_commands.categorizer_state`) @NJO-173 |

### Household, bank import and audit log pages

Checked against the code on 2026-12-28 (NJO-16).

| Legacy action | Desktop | Evidence |
|---|---|---|
| Household: create, join, leave, remove a member, new invite code, sharing settings | yes (G2) | `tests/test_desktop_household.py`, `HouseholdPage.test.tsx`. No browser run |
| Import: CSV and PDF, statement currency, inverted signs, review, skip duplicates | yes (5A, NJO-14); the review says how many CSV rows could not be read (NJO-146) and how many incoming payments are left out (NJO-139). PDF previews use debit and credit headers, including Isplata and Uplata, to leave out incoming payments even when there are no expenses (NJO-153). Zero placeholders can precede a nonzero debit or credit (NJO-155). Borderless PDF tables preserve space-grouped amounts and signs (NJO-151). The currency comes from the file; when the file does not name it clearly, nothing is imported before the user confirms one (NJO-194) | `tests/test_pdf_import.py`, `tests/test_desktop_activity_import.py`, `ImportPage.test.tsx`, `desktop_ui/e2e/import.e2e.ts` (CSV) |
| Audit log: list, only changes by the agent | yes (G4), and a filter by action | `tests/test_desktop_audit_log.py`, `AuditLogPage.test.tsx`. No browser run |

### NJO-13: action coverage of the recurring, loan and big purchase pages

Every change runs in one transaction with an Idempotency-Key, and a change to
an existing item needs its `revision` as If-Match.

| Legacy action (`app_pages/recurring.py`) | Desktop |
|---|---|
| Add a template (a duplicate is prevented) | yes |
| Monthly checklist: due, overdue, logged | yes |
| Log now with the actual amount, once per month | yes |
| Edit all fields, pause and resume | yes. The EUR value changes only when the amount or currency changes; legacy converts again on every save |
| Remove (makes the template inactive) | yes. Removed templates stay in a list, so an edit can bring one back; legacy cannot |
| Reorder inside a category, by mouse or keyboard | yes, by dragging or with up and down buttons |
| Drag a template to another category | yes, to any place in it. For the keyboard, through Edit |
| Reorder and collapse the category groups | yes. The arrangement is shared with the legacy page |

| Legacy action (`app_pages/loans.py`) | Desktop |
|---|---|
| Add a loan, edit its terms and notes | yes. A start date is required on save |
| Log a payment | yes. The expense and the loan payment are written together |
| Early repayment with a fixed or percentage fee, optional save as default | yes, with the total shown before saving |
| Mark paid off, reopen | yes |
| Delete (payments remain as expenses) | yes, after a confirmation |
| Remaining debt, next interest and principal, payoff date, overdue, payment history | yes |

| Legacy action (`app_pages/big_purchases.py`) | Desktop |
|---|---|
| Add an item, with unallocated funds, an existing savings goal or a new one | yes. The item and a new goal are written together |
| Edit all fields and the funding | yes. The EUR value changes only when the price or currency changes |
| Status wishlist or saving | yes |
| Buy (expense and savings withdrawal together, at the current rates) | yes, after a confirmation |
| Refund and restore | yes |
| Delete | yes, after a confirmation. As in legacy, it is permanent and keeps the expense |
| Reorder inside a category | yes, by dragging or with up and down buttons |
| Drag an item to another category | yes, to any place in it. For the keyboard, through Edit |
| Reorder and collapse the category groups | yes, and it is saved. Legacy forgets it |
| Work-hours per item, priority matrix | yes |

### NJO-14: account and categories

Evidence: `tests/test_desktop_account.py`, `AccountSection.test.tsx`,
`CategoriesSection.test.tsx`, browser run `desktop_ui/e2e/account.e2e.ts`.

| Legacy action (`app_pages/settings.py`, sidebar) | Desktop |
|---|---|
| Change password (current password needed) | yes, and it signs out the other desktop sessions of the user (NJO-48). Paired phones stay paired |
| Delete the account with all data (type DELETE) | yes |
| Sign out | yes, and signing in again needs no restart, also after a long time or when the session has ended (NJO-51) |
| Add, rename and reorder categories, edit subcategories | yes, one revision covers the whole list |
| Delete a category and move its entries | yes. A move is refused if both categories have a budget in the same month |
| Register and first-run setup | yes, see below |

### NJO-49: account creation and first setup

Evidence: `tests/test_desktop_signup.py`, `CreateAccountPage.test.tsx`,
`SetupPage.test.tsx`, browser run `desktop_ui/e2e/signup.e2e.ts`.

| Legacy action (`auth.py`, `onboarding.py`) | Desktop |
|---|---|
| Create an account (same username, email and password rules, `ALLOW_REGISTRATION`) | yes. It needs the startup cookie and the same origin, as sign-in does. The new user is signed in at once |
| Message for a taken username or email | **Different on purpose:** one answer for both, after the same bcrypt work, and at most 5 valid attempts in 60 seconds. A refused attempt still shows that one of the two is taken |
| Welcome page, currency with its rate, monthly budget | yes. The budget starts at the stored value; legacy starts at 0 |
| Opening cash, savings goals, term deposits, loans, holdings, with a preview | yes, through the same `create_opening_snapshot` |
| Start with no opening balances | yes |
| The setup must be finished before the app opens | **Different on purpose:** "Finish later" opens the app. The setup is offered again at the next start or sign-in |

### NJO-46: action coverage of the budgets page

Evidence: `tests/test_desktop_plan_budgets.py` (it compares the suggestions
with the running legacy page), `PlanPage.test.tsx`, browser run
`desktop_ui/e2e/plan.e2e.ts`.

| Legacy action (`app_pages/budgets.py`) | Desktop |
|---|---|
| Overall budget with spent, percent and left this month | yes. Amounts are shown in EUR |
| Budget for a category or a subcategory, in any month | yes |
| Enter an amount in another currency | yes, stored in EUR at the user's rates |
| Suggest from my history | yes. "Use" fills the form, and saving stays a separate step |
| Spent against budget for each row, subcategories included | yes, for every month (legacy: this month) |
| List the rows of all months, delete a row after a confirmation | yes |

A suggestion is in EUR, so "Use" also sets the currency to EUR. The legacy form
keeps the chosen currency and puts the EUR number into it.

### NJO-52: action coverage of the insights page

Evidence: `tests/test_desktop_insights.py` (it compares the cards and the
category table with the running legacy page), `InsightsPage.test.tsx`, browser
run `desktop_ui/e2e/insights.e2e.ts`. The AI summary was tested with a fake
provider, not with a real key.

| Legacy action (`insights.py`, `app_pages/insights_view.py`) | Desktop (`/insights`) |
|---|---|
| 14 kinds of insight cards | yes. Both pages use `services/insight_cards.py`. Amounts are shown in EUR |
| AI summary of the month | yes, after a click on a button, with a notice of what the provider gets (legacy: sent each time the page opens) |
| Anomaly scan with severity and reasons | yes. The multiple of the category median is part of the reasons |
| Subscription watch, add one to the recurring bills | yes |
| Month-over-month by category | yes. Insights and Ask show one percentage, rounded once to one decimal, and none when the earlier total is not above zero (NJO-84, `tests/test_ask_without_ai.py`). The AI summary gets the percentage by the same rule (NJO-116, `tests/test_service_smoke.py`), and so does MCP `get_insights` (NJO-131, `tests/test_mcp.py`) |

### NJO-47: action coverage of the forecast page

Evidence: `tests/test_desktop_insights.py` (it compares all three methods, the
savings scenario and the model tables with the running legacy page),
`InsightsPage.test.tsx`, browser run `desktop_ui/e2e/insights.e2e.ts`.

| Legacy action (`app_pages/forecast.py`) | Desktop (`/insights`) |
|---|---|
| Forecast method: period average, 7-day average, model | yes. Without enough history the model method shows the period average and says so |
| Projection with its range, pacing, days left, budget verdict | yes. Amounts are shown in EUR |
| Fixed bills against discretionary spending | yes |
| Savings scenario: sliders for monthly income and fixed bills | yes |
| Model accuracy: MAE, sMAPE, bias, rolling origins, reason | yes, always visible (legacy: only with the model method) |
| Predicted next month by category | yes, always visible (legacy: only with the model method) |

Two number changes. The desktop forecast (and the Ask answer that uses it) now
gives the recurring bills to the model, as the legacy page does, so another
model can win. On both pages, a salary in another currency is converted to EUR
before the savings scenario; the legacy page used the plain number as EUR.

### NJO-45: action coverage of the travel page

Evidence: `tests/test_desktop_travel.py`, `tests/test_desktop_travel_budget.py`
(it compares the numbers with the running legacy page), `TravelPage.test.tsx`,
browser run `desktop_ui/e2e/travel.e2e.ts`. Place search and weather were
tested with recorded answers, not against the real services.

| Legacy action (`app_pages/travel.py`) | Desktop |
|---|---|
| Spending for a month, quarter, year or custom period, per month | yes |
| Budget share of the period, balance, percent used | yes, in EUR |
| Vacation savings goal | yes |
| Yearly budget and the categories that count as travel | yes, revision-checked |
| New trip with local currency and participants, delete, packing checklist | yes |
| Pacing: day x of n, amount per day, spending against the even plan | yes |
| Savings gap and amount per month for an upcoming trip | yes |
| Destination search (Nominatim) | yes. The chosen place is stored with the trip |
| Weather for the trip dates (Open-Meteo) | yes, after a click |

Trip spending follows the legacy rule: travel categories inside the trip dates.
Expenses that are linked to a trip count for that trip only.

### NJO-14: phones and sync conflicts

Evidence: `tests/test_desktop_sync_admin.py`, `SyncSection.test.tsx`, browser
run `desktop_ui/e2e/account.e2e.ts`.

| Legacy action (`app_pages/settings.py`, Sync tab) | Desktop |
|---|---|
| List paired phones with the last sync | yes |
| Pairing code with QR code and payload | yes. No idempotency key, because a stored reply would keep a second copy of the code |
| Revoke a phone | yes. No revision, because a sync changes the row and must not block a revoke |
| Resolve a conflict with the phone or PC version | yes. Shows the PC record as it is now, and stops if it changed after the list was read |

### NJO-14: export, backup and inbox settings

Evidence: `tests/test_desktop_data.py`, `DataSection.test.tsx`, browser run
`desktop_ui/e2e/account.e2e.ts`. Not proven: the save dialog in the packaged
Windows app (`ALLOW_DOWNLOADS` in `launcher.py`), and a real GitHub upload.

| Legacy action (`app_pages/settings.py` Data tab, `app.py`) | Desktop |
|---|---|
| Export everything (zip) or one table (xlsx) | yes. The inbox account is no longer exported, also on the legacy page |
| Back up the database now | yes |
| Automatic backup once a day, on this PC and on GitHub | yes, a background loop in the launcher (`services/daily_jobs.py`) |
| GitHub backup settings, upload now, last result | yes. The token is write-only |
| Inbox settings (IMAP) | yes. A new server needs the password again |
| Read order emails from the inbox | on the Activity page (NJO-44) |

### NJO-14: email alerts

Evidence: `tests/test_alert_emails.py`, `tests/test_desktop_data.py`,
`DataSection.test.tsx`. Not proven: a real SMTP server.

| Legacy action (`notifications.py`) | Desktop |
|---|---|
| Email settings, reminder days, weekly summary on or off | yes. A new server needs the password again |
| Send a test email | yes, with the saved settings |
| Emails for budgets, bills, loan payments and the weekly summary | yes, an hourly check in the launcher (`services/alert_emails.py`). It shares the sent markers with the legacy page |
| Reminder only on one exact day | changed: from that day on, once, until the payment is logged |
| Pop-up messages and bill counts in the sidebar | the Home page shows attention items |

### NJO-14: rewards

Evidence: `tests/test_desktop_rewards_actions.py`, `RewardsPage.test.tsx`.

| Legacy action (`app_pages/rewards.py`, `app.py`) | Desktop |
|---|---|
| Fun money allowance and pool | yes, in EUR like the rest of the page |
| Bonus queued for a later month | yes, shown under the fun money |
| Create and delete an own milestone | yes. A won reward stays after a delete |
| Award badges and own milestones | yes, when the page opens and in the hourly check. Before, only the legacy app awarded them |
| Fun money spent | changed for both: own and renamed categories count too, as on the phone |

### NJO-14: household

Evidence: `tests/test_desktop_household.py`, `HouseholdPage.test.tsx`. Combined
spending by category and by member is on the desktop page. Two members with the
same name are shown apart; the legacy page adds them together.

### NJO-14: dashboard

Evidence: `tests/test_desktop_home_overview.py`, `HomePage.test.tsx`, browser
run `desktop_ui/e2e/home.e2e.ts`.

| Legacy action (`app_pages/dashboard.py`) | Desktop Home |
|---|---|
| Month, quarter, year or custom period | yes, for all numbers and charts |
| Household view | yes. Totals, categories and the largest expenses; personal numbers stay hidden |
| Income, expenses with the change, saved, after goal funding, savings rate, fixed costs, debt, net worth | yes. Net worth also counts locked term deposits and unallocated cash (NJO-136), as on the Wealth page; the legacy dashboard leaves them out |
| Budget alerts and progress | yes, over or close to the budget, and the budget chart |
| Upcoming bills, allocation, plan of this month, fun money | yes |
| One-tap logging, change the amount once, edit the buttons | yes. Changed: the legacy page allows one entry a day with the same text and amount. Here a second tap logs a second entry, and a lost reply never logs twice |
| Saved charts: show, move, remove | yes. They follow the period |
| Handoff to Ask | yes, the question is filled in but not sent |
| Income split rules | on the Income page (NJO-12) |
| Collapse a panel | yes. Both apps share the folded state. The secondary charts are under "More charts", closed at each start |
| Card with the AI and model status | yes, the same text on both apps |

Redesign, first part (2026-12-28): the menu has Home, Activity, Plan, Wealth
and Insights, and Settings at the right; the other pages are inside these. Home
starts with "Left to spend", the same number as "Budget remaining" on Plan. The
"Quick actions" panel is gone, because the menu has its links. The
other pages show each part in a panel; forms that are not used often are folded.
The phone app has the same colors and names: Home, Activity, Plan, Wealth and
Insights, and Settings under the gear. Since NJO-77 the category budgets come to
the phone with every sync, read-only, so its Home shows the same "Left to spend"
as the PC, and its Plan lists the budgets of the month. The new phone
screens were checked in a browser with invented data. Nikita installed the
Android build on 2026-12-28 and reported that it works.
Since NJO-85 the expense form on the phone shows the day it will save: the local
day in the current month, and a day that the user must choose in another month.
Since NJO-114 the forms for income and savings moves have the same date field.
Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-126 the edit sheet on the phone also shows and changes the day of an
expense, an income entry and a savings move. Only a changed day is sent. The day of a
move between a goal and its term deposit is fixed, as on the PC. A new month of an
expense that pays a recurring bill also moves the payment of that bill, as on the PC,
and the sheet says so. The income and savings lists in Activity are sorted by day.
Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-130 the phone knows which savings and income entries the PC app wrote itself
(interest, term deposits, planned purchases, investment sales). Their day and amount are
read-only on the phone, and they cannot be deleted there; such an income entry is
completely read-only, as on the PC. The sync API refuses these changes too: it records a
conflict in which only the version of the PC can be kept. Checked in a browser
simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-86 the phone finds expenses in its own ledger, offline: a search in the
note and category, a category filter, and one month or all months. A tap on an
expense on Home or Activity opens the edit sheet over that screen. There is no
currency filter yet. Checked in a browser simulation, not on a phone (NJO-18).
Since NJO-93 the phone shows the sync state on Home, and on Activity when there is
something to do: changes that are not sent, entries that the PC refused, conflicts,
a failed sync and an old last sync. Settings has one button, "Sync now", and lists
what it sends. A refused entry opens in the edit sheet from Settings. Checked in a
browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-96 an expense on the phone has a description, notes and a subcategory of
the PC's list. Before, the phone had one "note", which is the description on the PC.
The first sync after the update gets all entries once, because the stored expenses
have no notes. Until then the edit sheet says so and does not offer these two
fields. The update of an old phone database was checked in a browser simulation
with the version before and a real PC sync API, not on a phone (NJO-18).
Since NJO-97 the phone shows amounts in the display currency of the PC, with the
rate of the last sync and the number format of the PC. Only the shown text is
converted: stored and queued amounts do not change. `GET /api/v2/bootstrap` also sends `rates_updated_at`. The phone warns when
the rate is more than 7 days old or has no date, and shows EUR with a warning when
there is no usable rate. Checked in a browser simulation with a real PC sync API,
not on a phone (NJO-18).
Since NJO-102 an expense on the phone has its original amount and currency, in the
form and in the edit sheet. The other entries are still typed in EUR. The phone
shows an estimate in EUR with the rate and its day; the PC calculates the final
value, and Settings says when it differs. Without a rate the phone saves nothing
and keeps the draft, also after a restart. An expense in the display currency shows
the typed amount, as on the PC. A repeated change with the same amount and currency
keeps its EUR value on the PC when the rate has changed. Checked in a browser
simulation with a real PC sync API and a phone database of the version before, not
on a phone (NJO-18).
Since NJO-119 the phone gets the open conflicts with every sync and stores them in
its encrypted database, so they stay after a restart or a lock, also offline. A
choice on the phone also starts a sync, so the phone shows the chosen
version at once. Checked in a browser simulation with a real PC sync API, not on a
phone (NJO-18).
Since NJO-123 the PC sends its version of an entry again with every new conflict, so
"Keep PC" leaves the phone and the PC the same, also for an edit that waited while the
phone got the change of the PC (more than 500 waiting edits, or an edit made during a
sync). Checked with the phone's sync code and the real sync API, not on a phone (NJO-18).
Since NJO-156 an entry that was deleted on the PC also leaves a phone that had a waiting
edit with the same values, and an edit of a deleted entry with other values is a
conflict. Checked in the same way.
Since NJO-159 the conflict card on the phone shows the entry as the PC has it now, and
"Keep mine" is refused if the PC changed the entry after the card. An installed phone app
from before that is protected too, by the time of its last sync. Checked with the phone's
sync code and the real sync API, not on a phone (NJO-18).
Since NJO-157 an edit that the phone made after a new pairing, but before the first sync, no
longer replaces a PC change without a conflict. It happened with one edit, not only with
more than 500. Checked in the same way.
Since NJO-158 an edit that the PC refuses, for example of the amount of a monthly interest
entry, gives a second phone no conflict any more. Checked in the same way.
Since NJO-160 "Keep mine" with an amount that came without a currency keeps the currency
of the entry, and the EUR value is the one of the same edit without a conflict. Checked
with the real sync API for expenses, income, savings, savings accounts, loans, holdings and trips.
Since NJO-168 an edit that the user makes during a sync no longer replaces a PC change without
a conflict, if the answer of the sync before was lost. It needs the new phone app and the new
PC app. Checked with the phone's sync code and the real sync API, not on a phone (NJO-18).
Since NJO-171 the PC knows which sync times it gave to a phone. So an edit of a phone that
moves between two PCs with a copy of the same data does not replace a PC change without a
conflict, and the phone gets every row again. The installed phone app gets this with the PC
update. Since NJO-177 this also holds if the clock of the old PC ran ahead, and since NJO-186
if the clock of this PC is set back while the app runs. Checked with the real sync API, not on
a phone (NJO-18).
Since NJO-165 a sync change of only the currency also gives the entry a new EUR value, for
every synced kind with an amount. The phone app never sends such a change.
Since NJO-174 "Keep mine" on an income entry or a loan no longer brings back an old budget,
hourly rate or early repayment fee that the phone did not send. Checked with the real sync API.
Since NJO-175 an automatic price refresh no longer refuses "Keep mine" of a holding, and since
NJO-176 "Keep mine" says that nothing was saved if the PC no longer has the entry. Both work
with an installed phone app. Checked with the real sync API, not on a phone (NJO-18).
Since NJO-118 the conflict card on the phone lists only the fields that the phone sent
and that are different on the PC, with readable names. Before, it listed up to 20
database columns, and the two buttons came after them. An amount is shown with its
currency. The text says if the entry was deleted on the phone or on the PC, and names an
entry that is no longer on the phone. Checked with conflicts of the real sync code and by
rendering the screen to text, not in a browser and not on a phone (NJO-18).
Since NJO-144 the local AI model answers the JSON steps of Ask at temperature 0 and with a
grammar of the tools. It can only write a tool call in the right form or say that it is
ready to answer; only an answer that reaches the length limit is cut off. Its context
size is a setting (4096 tokens by default, before always 2048). A step that does not fit
leaves out the chat history, then answers from the results it has, then says that the
question is too long. Checked with llama.cpp 0.3.34 and small models with random weights
and real tokenizers, which shows the form but not if the right tool is chosen: no trained
model could be downloaded there. `python -m qa.eval_local_model model.gguf` measures that.
Since NJO-110 the edit sheet on the phone has the visible labels and the amount
rules of the entry form. A wrong amount is not saved, and the sheet stays open and
says why. An amount that the user did not change keeps its exact stored value.
Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-112 an edit or a deletion on the phone and its queued change for the PC are
stored together or not at all. If the save fails, the sheet stays open and says why.
Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-115 the edit sheet on the phone follows an entry that gets another id in a
sync. If a sync removed the entry because it was deleted on the PC, Save and Delete say
so, and the typed text stays until the user closes the sheet. Checked in a browser
simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-120 a sync also updates the open edit sheet on the phone. A field that the
user did not change shows the new value of the PC. If the PC changed a field that the
user is changing too, the first Save shows the value of the PC, and only a second Save
replaces it. Checked in a browser simulation with a real PC sync API, not on a phone
(NJO-18).
Since NJO-117 the paired phone also syncs by itself after an app start and after an
unlock. Before, it did so only when the user came back to an app without the biometric
lock. Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-132 such a sync that cannot reach the PC is not shown as a problem: the phone
says "PC not reachable" in a neutral colour. The warning after more than a day without a
sync stays, and so does an earlier real problem, for example a refused token. A failed
"Sync now" still shows the full error. Checked in a browser simulation with a real PC
sync API, not on a phone (NJO-18).
Since NJO-94 Plan on the phone shows the category budgets of every month that has
one, read-only and offline, with the budgets of subcategories. It has different
texts for no pairing, no data yet, a PC app that sends no budgets and an empty
month, and shows the time of the last refresh. The PC keeps no history of the
overall budget, so the phone shows it only for the current month. The spending of a
subcategory is shown only if the phone knows the subcategory of every expense in that
category and month. Checked in a browser simulation with a real PC sync API, not on a
phone (NJO-18).
Since NJO-95 Insights on the phone compares the spending of a chosen month with the
month before, in total and for each category, offline and without a model. The
percentage follows the rule of the PC (NJO-84): rounded once, and none when the
earlier total is not above zero. Without expenses in the month before it says so. A
tap on a category opens its expenses of that month in Activity. Checked in
`mobile/core/test/monthComparison.test.ts` and in a browser simulation with a real PC
sync API, not on a phone (NJO-18).
Since NJO-103 a tap on a row in Wealth on the phone opens read-only details: what the
amount is, active or closed, the units of a holding, and where the values come from.
The phone stores the units and the loan status for this, only for reading. A holding
also opens the edit sheet of Activity, which changes only its symbol or deletes it.
Term deposits and loans have no edit button there: the check of the term rules is
still open (NJO-18, S3), and the loan editor changes the principal. The details name
the place on the PC instead. The editors in Activity did not change. Checked in
`mobile/core/test/wealthDetails.test.ts` and in a browser simulation with a real PC
sync API, not on a phone (NJO-18).
Since NJO-105 Plan on the phone shows the recurring bills of the current month,
read-only and offline: overdue, due, logged, or not started yet. The states follow the
rules of the PC, checked against states recorded from the PC code
(`protocol/golden/recurring.json`, `mobile/core/test/recurringBills.test.ts`). A bill
that was removed on the PC is left out. Logging and changing a bill stay on the PC.
Checked in a browser simulation with a real PC sync API, not on a phone (NJO-18).
Since NJO-181 the phone also stores the notes of a bill, so a bill with the average of
another payment shows "Monthly average, nothing to log", as on the PC. After the app
update the next sync brings the notes, because every sync has all bills. The sync
contract did not change. Not checked on a phone (NJO-18).
Since NJO-108 Plan on the phone shows the trips of the PC, read-only and offline: the
envelope, what is spent and left, the dates and the pace, with the participants and the
packing checklist in the details. All travel spending of the year is a separate panel.
Which expenses belong to a trip follows the PC, checked against answers recorded from the
Travel page (`protocol/golden/travel.json`, `mobile/core/test/trips.test.ts`). A trip that
was deleted on the PC leaves the phone, and its expenses stay without the link. Planning a
trip, the weather and the savings gap stay on the PC. Checked in a browser simulation with
a real PC sync API, not on a phone (NJO-18).
Since NJO-104 Insights on the phone opens "Ask the PC", which sends a question to the
existing `POST /api/v2/ask` of the paired PC and shows the last answer with its source,
period and currency (always EUR). It is read-only: no part of the app calls
`/api/v2/ask/apply`, and a budget request only names the place on the PC. The PC answers
without an AI model, so other questions are left to Ask on the PC. Offline, no answer in
30 seconds and an ended pairing have their own texts. The answer is never stored. Checked
in `mobile/core/test/askText.test.ts` and in a browser simulation with a real PC sync
API, not on a phone (NJO-18).
Since NJO-127 every question that the PC answers without an AI model gets a sentence, also
budget runway, savings progress, unusual expenses and price changes, which gave raw JSON
(`tests/test_ask_without_ai.py`). The budget runway counts the same budget and spending as
the Home page: the overall budget, or the category budgets with only their own spending.
Since NJO-128 a price change of a regular payment is found from the first payment with the
new price, in Ask and in the subscription list on Insights, with its date and in the
currency of the payments. A bill that varies counts only when it changes by more than
5 times its usual step (`forecasting._price_changes`, `tests/test_forecasting.py`).
Since NJO-166 the subscription list shows the price now, and "Add" makes a recurring bill
of it in the currency of the payments. Without a change it is the median of the last 15.
Since NJO-169 the list names the active recurring bills of the same merchant. With another
price, the user can update that bill or add another one; with the same price, neither.
Since NJO-172 a weekly, quarterly or yearly payment gives a recurring bill of its average per
month (52, 4 or 1 payments a year / 12), because a bill counts every month. The page shows
that amount before the user adds the bill. A bill with the full price of such a payment is
not changed by the app; the list offers to update it. An average that the user logs from the
bill is not a payment of the subscription (`forecasting._own_payments`).
Since NJO-178 the notes of such a bill have the sentence "Average of 120.00 EUR each year."
By this sentence (`domain/periods.AVERAGE_NOTE`) Plan shows the bill as "Monthly average,
nothing to log", and Home and the bill emails leave it out of what is still to pay. It still
counts in the monthly total. Without the sentence it is a normal bill. The phone uses the
same sentence since NJO-181.

### NJO-14: action coverage of the savings page

Every change runs in one transaction with an Idempotency-Key, and a change to
an existing item needs its `revision` as If-Match. Since NJO-55 this is also
true for the older routes: rename and archive a goal, settle and archive a
term, both restores, and the budget actions (a new budget sends `new`). A
deposit, a withdrawal and the monthly interest only add entries and need no
revision.

| Legacy action (`app_pages/savings.py`) | Desktop |
|---|---|
| Deposit, withdraw, create a goal, open, settle, archive and restore a term | yes (5D and 5E) |
| Edit the target and rate of a goal | yes. The name is changed with Rename |
| Edit an entry | yes. The EUR value changes only when the amount or currency changes. Date, amount, currency, rate and notes of an entry that a term or a purchase owns are fixed |
| Move an entry to the trash, restore entries and terms | yes. If this, or an entry edit, makes the goal or the unallocated cash negative, both apps ask first (NJO-41) |
| Edit a term deposit | yes, active terms only. **Different on purpose:** a changed amount also debits or credits the goal, so the total stays the same; legacy changes only the term |
| Progress with locked money, interest earned, average entry, projection | yes. Interest is counted once per goal |
| Charts: balance, interest rate, projections | yes |
| Values in the display currency | yes, see "NJO-59: display currency" |
| Excel export | on the Settings page |

### NJO-14: Ask

Evidence: `tests/test_desktop_ask.py`, `AskPage.test.tsx`, browser run
`desktop_ui/e2e/ask.e2e.ts`.

| Legacy action (`app_pages/ask.py`) | Desktop |
|---|---|
| Chart of the answer | yes, from the rows of the tool, checked by `ai/charts.py` |
| Save the chart | yes, the same three charts as before; it appears on Home |
| Chat history, clear chat | yes. It lives until sign-out and is never stored. A model gets the last 4 messages, redacted first |
| Sources with transactions and raw result, budget proposal | yes. The newest answer or error is directly under the question; earlier messages and the suggestions are closed after the first answer (NJO-82) |
| Let the model add an expense, income or recurring bill, and change or delete an expense or recurring bill | yes, approved by the owner on 2026-12-28. The model only offers the change (`ai/changes.py`). A card shows the values, and the Confirm button sends it to the endpoint of the normal form, with an Idempotency-Key and, for an edit or a delete, the revision. The old page saves an entry up to the threshold without a question; desktop always asks. If the model answers about a change without an offer, the answer starts with "No entry was changed." |
| Undo | yes for expenses. Income and recurring bills can be changed on their own pages |
| Let the model link a planned purchase to a goal | no. No tool shows the purchases to the model, so it could not name one on the old page either. The Plan page has this link |

### NJO-14: action coverage of the portfolio page

The Wealth page shows the portfolio. Every write runs in one transaction with
an Idempotency-Key, and a sale or removal needs the holding's `revision` as
If-Match.

| Legacy action (`app_pages/portfolio.py`) | Desktop |
|---|---|
| Record a buy with the total paid | yes. Since NJO-183 with the exchange rate of its day |
| Sell units, oldest first, with withheld tax | yes. Two equal sales on one day both count; legacy ignores the second. Both apps ask before a sale at a price more than 10 % away from the last quote (NJO-43). Since NJO-183 the exchange rate of the sale day converts the proceeds; before, the average rate of the buys did |
| Remove a holding | yes, after a confirmation |
| Import a generic or IBKR file: preview, template, all or nothing | yes. The template download in the packaged app is not checked yet |
| Refresh prices | yes, on request and once a day at sign-in. A refresh on request saves the quotes together and names the symbols without a quote. Tests use fake quotes; the live price services were not reached |
| Totals, gain in EUR and %, open lots, trade list | yes |
| Charts: allocation, value over time | yes. A symbol that is removed and bought again starts a new history. A day without a price uses the last known price and the quantity of that day. A sold holding stays in the history until its sale day, a removed one does not. A holding without any price counts at its cost in the totals, and the page names it (NJO-134) |
| Values in the display currency | yes, see "NJO-59: display currency" |

### NJO-59: display currency

Evidence: `money.test.tsx`, `tests/test_desktop_insights.py`, browser run
`desktop_ui/e2e/settings.e2e.ts`.

Amounts are stored, calculated and sent in EUR. `desktop_ui/src/app/money.ts`
converts them for display on every page, with the rates of `GET /bootstrap`
and the rounding of the legacy `fmt` (`ui/formatting.py`). A record in another
currency shows the typed amount in brackets. If the typed currency is the
display currency, only the typed amount is shown, as in legacy `fmt_row`.
Since NJO-121 an open page is drawn again when the display currency changes, so a
page opened while Settings still saves shows the new currency when the save ends.

These stay in EUR and say so: input fields for EUR values, the "In EUR" column
of the import preview, the budget proposal on Ask, setup, error messages of the
services, AI texts, badge texts, the note on a recurring price change and the
funding line of a purchase. Legacy also shows the last three in EUR. **Different on purpose:** a
negative amount reads `-€5.00`; legacy prints `€-5.00`.

### NJO-44: action coverage of the log expense page

Evidence: `tests/test_desktop_activity_history.py`,
`tests/test_desktop_activity_mutations.py`,
`tests/test_desktop_activity_email.py`, `LiveActivityPage.test.tsx`,
`EmailCandidates.test.tsx`,
browser run `desktop_ui/e2e/activity.e2e.ts`. Every change takes an
Idempotency-Key, and a change to an existing expense needs its `revision` as
If-Match (428 without it, 409 when stale).

| Legacy action (`app_pages/log_expense.py`) | Desktop |
|---|---|
| Add with date, currency, notes, category and subcategory | yes, the server converts to EUR |
| Suggest a category and learn from the user's choice | yes |
| Also save as a recurring template | yes, in the same transaction. An equal active template is reused; undo removes only the expense |
| Prevent a duplicate (same day, description and EUR amount) | yes, with "Add it anyway"; legacy cannot add it |
| Search descriptions, filter by category and currency, 25/50/100 rows, newer and older | yes, over all months. The search text is plain text; legacy reads it as a regular expression |
| Edit all fields | yes, one row at a time; legacy saves several rows together. The EUR value changes only when the amount or currency changes |
| Move several rows to the trash | yes, all or none |
| Restore a trashed expense | yes, newest deletion first |
| Scan a receipt | yes (5A). An item amount that can be read in two ways gets a warning (NJO-229) |
| Download expenses.xlsx | yes, the `expenses` file of the Settings export. It also holds the trashed rows, marked in `is_deleted` |
| Paste an order email and book or discard each item | yes, with the currency of the email; without a clear one the user has to choose it (NJO-194). The same for an amount that can be read in two ways, such as "2 350,40" (NJO-229). Legacy books every amount as EUR |
| Fetch unseen emails from the inbox | yes. An email is marked as read only after each of its items is booked or discarded, or if it has none; legacy marks it at once and can lose it |

In a window of 992 px or less (the default is 960), the main fields are one row
above the history, and subcategory, notes and the recurring choice are under
"More details" (NJO-81, `desktop_ui/e2e/activity-compact.e2e.ts`).

Keyboard focus (NJO-89, `desktop_ui/e2e/activity-focus.e2e.ts`): the "Add
expense" link of the menu goes to Description; other navigation, Back and a
refresh do not move the focus. Edit goes to the first field. Save and Cancel go
back to the row, or to the next row or the history title if the row is gone.
Delete goes to the Edit button of the next row, or to the history title (NJO-122).
The "Add expense" button goes to Description after a save. After a failure the
focus stays on the button. A focus that the user moved during a save stays there.

Paging (NJO-101): when the last row of the last page goes away, the list shows the
page before it and stays there when the list grows again. The history and the trash
have separate pages.

Undo of a list change (NJO-113, `desktop_ui/e2e/activity-compact.e2e.ts`): the bar
and its error stay at the top of the window while the list scrolls. The bar is
narrow and leaves the checkbox and the buttons of the rows free.
The error of a failed edit, delete, restore or "Move to trash" is in the same place
and names the change, for example "Delete failed: …" (NJO-129). An older Undo next to
it then reads "Undo previous change". The next change, Undo or Cancel removes the error.

### NJO-90: dates and budgets behind the desktop totals

Evidence: `HomePage.test.tsx`, `period.test.ts`, `desktop_ui/e2e/home.e2e.ts`.
Home now starts with the totals of the chosen period and its first and last day;
"Left to spend this month" comes after them. While a new period loads, or if it
fails, the old numbers keep their own dates. Without a budget, Home shows the real
spending of the month and the setup link. With category budgets only, it says
that the spending is in the budgeted categories. Activity, Plan and Insights show
the last day that is included. No calculation changed. Not checked in the real
Windows window.

### NJO-124: budgets of a longer period on Home

Evidence: `tests/test_desktop_home_activity.py`, `HomeCharts.test.tsx`. For a
category with a budget, Home counts only the spending in the months that have a
budget for it, and says "1 of 12 months has a budget" if some months have none.
This applies to the budget list, "Budget exceeded" and `plan_progress` (without an
overall monthly budget). A category without a budget still shows all its spending.

### NJO-91: trip spending and all travel spending

Evidence: `TravelPage.test.tsx`, `desktop_ui/e2e/travel.e2e.ts`. The Travel page
names two totals. "All travel spending" counts the travel categories in the chosen
period, with or without a trip. "All trips" is above the trips table, counts each
expense once and does not follow the period. Without a trip, the page says so and
offers "Create a trip". Without a budget, it shows "Not set" and no balance. Only
labels and layout changed, no calculation. Not checked in the real Windows window.

### NJO-92: links to the sections of Settings

Evidence: `SettingsPage.test.tsx`, `desktop_ui/e2e/settings-sections.e2e.ts`. Settings
has a list of links to its sections, and each section has its own address, for
example `/settings#ai`. The link "AI and model settings" on Home uses it. A link, a
refresh, Back or Forward to such an address shows the section and moves the focus to
its heading. The section stays in view while other sections load, until the user does
something. A link opens no form and starts no pairing. Not checked in the real
Windows window.

### NJO-98: links to the sections of Plan, Income and Insights

Evidence: `PlanPage.test.tsx`, `desktop_ui/e2e/plan-sections.e2e.ts`. The row "Planning
tools" uses the same links as Settings (NJO-92), for example `/plan#recurring`. They
replace the `#plan-...` addresses of the redesign, which stopped too early while the
page still loaded. "Debt", "Recurring / month" and "Manage savings" open their section,
and "Set a budget" on Home opens the budget form. Back returns the focus to the link
that was used. Only links, headings and layout changed, no calculation. Not checked in
the real Windows window.

Income (`IncomePage.test.tsx`, `desktop_ui/e2e/income-sections.e2e.ts`) has the same
list, for example `/income#history`. "Income in this month" and "Fixed salary" open
their section. "Raises" has no link, because it is directly under the fixed salary.
Not checked in the real Windows window.

Insights (`InsightsPage.test.tsx`, `desktop_ui/e2e/insights-sections.e2e.ts`) has the
same list, for example `/insights#forecast`. "Next month forecast" opens the prediction
by category. The savings scenario is always on the page and says if the forecast is
missing. "Spending pace" has no link, because it is always first, and "In short" has
none, because it is not always on the page. Not checked in the real Windows window.

## Accepted slices (pre-incident; work survives in the restored tree)

Wave 0 audit + ledger (0.3/0.4); S1 golden regen; S2 concurrent-seed race fix
(`ensure_user_taxonomy_seeded`); #2 api.py error envelope + 18 stable codes;
#18 soft-deleted loans; launcher N1/N2; B/D1/D2 accept-reviews; E money-safety
review (rejected → fixes); desktop API/sync v4/frontend/mobile/records/tooling/E1+E2
in-tree commits; 5A Activity review parity ×5 units (bank import, receipts OCR,
suggest, duplicates; double-write + sync-divergence fixes); 5B Home charts ×2
(hand-rolled SVG); 5C budget mutations ×2 (incl. pre-existing db.py household-bump
crash fix); 5D-0 idempotency engine extraction; **5D savings money flows** —
implemented, reworked (R1 response-cap, R2 target carry, R3 in-transaction bumps +
rename no-release), and post-restoration gate-verified (verifier PASS incl. money
probes; code-reviewer clean; earlier pre-rework gates: architecture clean, verifier
PASS, security-auditor 1 Required [R3 — now verified fixed]).

## Required findings backlog

The backlog is from September and October 2026. On 2026-12-28 only rows 53, 54, 56,
58(a), 58(g) and 58(h) were compared with the code again. An "Optional" row without
RESOLVED may be fixed by a later pull request.

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | dashboard_api direct DB writes (service-owned-writes law) | Required | RESOLVED pre-incident (dashboard_commands) |
| 2 | api.py raw HTTPException vs envelope; SPA static 404s | Required | api.py RESOLVED; 404s remainder → #22 |
| 8–29 | (pre-incident backlog: launcher/port polish #21, errors-module extraction #22, resource caps #23–#25, architecture Wave-6 candidates #26 [engine extraction RESOLVED by 5D-0]–#29, CSRF-fallback footgun #28) | mixed | reconstructed summary; originals lost with the ledger |
| 30 | undo.py keyed-conflict check consulted only for consumed tokens — same key vs different still-live token dispatches both | Optional | filed 2026-09-08 (code-reviewer, restoration) |
| 31 | archive_goal_checked releases principal of UNCONFIGURED goals to unallocated on archive — deliberate seam; document so neither side gets "fixed" | Optional | filed 2026-09-08 |
| 32 | legacy (MCP) update-undo tokens lack stale protection (`expected_*` stripped) — documented legacy contract; revision law enforced on desktop surface only | Optional | filed 2026-09-08 |
| 33 | Missing savings tests: archive-seam conservation pin; resurrect-parity (target 0.0 + re-stamp); racing same-key double-spend; FX rate-change replay; cross-scope key-namespace doc test | Optional | filed 2026-09-08 (test-verifier) |
| 34 | Pre-5E: extract `run_idempotent` orchestration helper in services/idempotency.py (4th copy looms in 5E terms/interest; extends to undo path) | Optional | filed 2026-09-08 (architecture-reviewer, 5D) |
| 35 | Pin posted-only `interest_total_eur` + 1M-vs-10M target-cap product stances with accrual-fixture tests | Optional | filed 2026-09-08 |
| 36 | Restoration single-source files (unverifiable, rebuilt-to-contract): services/undo.py tail, UNDO_COMMANDS trio, ml/registry.py, README v1.2.1 sections, desktop_ui Travel/Wealth/Settings pages + tests, index.html | — | standing risk register |
| 37 | Term EDIT deliberately not exposed on the 5E wire: legacy raw-edit (app_pages/savings.py:327-379 via db.update_savings_account) can change the locked amount without the goal debit = zero-sum break. Design a safe-edit (rename/date/notes only, or amount-with-debit) before ever porting | Required-if-ported | **RESOLVED @NJO-14** (`services/savings_edit_commands.edit_term` moves the difference between the term and its goal in the same transaction; `tests/test_desktop_savings_edits.py`); was: filed 2026-09-08 (5E discovery) |
| 38 | REQUIRED-B-class sync findings (5E scope): open_term_from_goal goal debit and settle_term_account principal credit write EUR into the native `deposited` field with non-EUR currency (inconsistent triples; sync _recompute_derived_eur rewrites) — add optional `deposited` params, legacy-default byte-identical, new surface passes native | Required (5E) | **RESOLVED @c5e7452** (optional `deposited` params on open_term_from_goal/settle_term_account, default None = legacy byte-identical; native values on both term paths verified in-tree 2026-10-04); was: filed 2026-09-08 (5E discovery); fixes pinned in STATE.md 5E contract |
| 39 | Direct run_idempotent unit tests (lifecycle order via recording stub, key-gate-before-hash, validate-before-claim leaves no claim, release_on_error=False keeps claim, on_error None-vs-mapped, keyless touches no state) — currently pinned only transitively via consumers | Optional | filed 2026-09-09 (5E-0 verifier + architecture) |
| 40 | Hardcoded digest pins for the six savings operations + keyless-NaN ordering pin (mirroring the 620089f9… budget pin) | Optional | filed 2026-09-09 (5E-0 verifier) |
| 41 | budget-delete: comment/docstring that execute-internal typed errors are release-eligible under the scaffold (latent semantic shift vs old shape); run_idempotent entry assert engine.mode is SEPARATE_TXN; docstring "truthy"→"non-None" for on_error | Nit | filed 2026-09-09 (5E-0 code-reviewer) |
| 42 | Adopt receipts' module-level _ENGINE pattern for budgets/savings per-call engine constructors (avoids throwaway DB session per construction/decode) | Optional | filed 2026-09-09 (5E-0 architecture) |
| 43 | Savings deposit/withdraw/create commit-then-raise seam: a failure AFTER a successful commit (e.g. store_result) releases the key and a same-key retry double-executes (security-auditor probe: two 50.0 rows). Pre-existing from 5D, unchanged by 5E-0 | Required (money) | **RESOLVED by 5E-0b**: `_PostCommitGuard` write-carrying commit handshake in services/idempotency.py (before_flush mark → after_commit latch → after_rollback demote); post-commit failures keep the claim (retry 409 UNKNOWN, never double-write); read-only commits don't latch (budget-delete 404-retry contract restored + pinned). 2 gate rounds: round-1 Required (over-broad latch, 3 gates independently) fixed by the narrowed handshake; all four gates clean. Suite 1542/0/3 (+17 pins) |
| 44 | Mobile: sqliteStore drops ExpenseRow.tripId at storage boundary (no trip_id column); rowToTrip omits envelope_rate_at round-trip; applySnapshotRows silent-drop of un-storable tables needs a comment; boundedChecklist cap lacks a direct test | Optional | **RESOLVED @989b9b9** (tripId storage v2 migration; envelope_rate_at pull-mapping; applySnapshotRows comment; boundedChecklist boundary tests; sync matrix: offline/convergence improve); was: filed 2026-09-09 (mobile review) |
| 45 | Guard hardening (all latent, no production path): savepoint-wrapped writes can commit unlatched (documented in FORBIDDEN list; consider savepoint-aware latch); module-reload mark steal via constant `_WROTE_KEY` (version the key per registration); stale session.info mark across session.close() reuse (clear on after_begin); receipts-side F2 post-commit pin for pin-matrix symmetry | Optional | filed 2026-09-09 (5E-0b verifier + security + code-reviewer) |
| 46 | Term/savings bodies: `notes` uncapped on the wire (200k chars accepted/persisted) — add Field(max_length=500); note the 5D savings bodies share the class | Optional | **RESOLVED @4742a7a**; was: filed 2026-10-04 (5E security audit) |
| 47 | post_interest accepts future `asof` → books unearned interest as realized income (self-inflicted inflation; ledger identity holds) — reject asof > today() with typed envelope | Optional | **RESOLVED @4742a7a** (pre-claim validate; also closes the PAST direction — out-of-order asof double-booking fixed in the same commit); was: filed 2026-10-04 (5E security audit) |
| 48 | settle_term_account ignores is_deleted: wire can settle a trashed (≤€0.005) account, closing it with a principal-only credit AND the legacy inconsistent-triple shape (#38-class) — no-op on trashed accounts | Optional | **RESOLVED @4742a7a** (_term_trashed live-read guard, value-independent); was: filed 2026-10-04 (5E security audit) |
| 49 | 5E review nits: TERM_RESTORE_OPERATION lacks plan. prefix (DO NOT rename — pinned contract, would orphan stored claims); open_term signature allows None dates (route-gated; tighten); annual_rate_pct lacks transport ge/le (deliberate for exact delegate message — consistency note vs 5D); settle docstring trashed-active wording; one test name overpromises; count == post-cap length (decide semantics before 5G builds on it); 5G: Wealth should consume savingsTerms()/list_terms, not duplicate term value math in wealth.py | Optional/Nit | filed 2026-10-04 (5E code-reviewer + architecture + verifier) — count semantics PINNED post-cap (G1 test); Wealth reuse DONE (G1) |
| 50 | 9999-12 period overflow → 500 INTERNAL_ERROR on /insights, /home, /activity/expenses (OverflowError escapes _period's ValueError-only catch; same class as 5B R1) | Required (found by G6) | **RESOLVED @ff293a1**: _period catches (ValueError, OverflowError) → 422 PERIOD_INVALID; 9-case regression + charts parity pins |
| 51 | G-round nits: WealthPage formatGain(0) renders -€0.00 (prefer €0.00); Term-section loading spinner when wealth resolves first; /wealth redundant rates read (settings fetched twice per request); verifier's minor test gaps (5-month forecast seed, MIN_ROWS_FOR_ANOMALIES 19/20 boundary, _holding_value_eur degenerate paths, /wealth as_of effect on KPIs) | Optional/Nit | formatGain RESOLVED @60c297a; spinner + redundant-rates + test-gap sub-items still open; was: filed 2026-10-04 (G1/G6 reviews) |
| 52 | G4 audit-log: `AuditLogItem` response `Field(max_length=160)` sits over unbounded DB String columns (db.py:585+) — a legacy row with a longer action/table_name would 500 the whole read path instead of degrading (fail-closed bound; all current writers emit short constants); AuditLogPage lacks a stale-response guard on rapid filter toggles (identical to WealthPage/HouseholdPage pattern — app-wide improvement candidate); raw ISO timestamp render vs legacy "DD MMM YYYY, HH:mm"; JS JSON.stringify drops Python's trailing `.0`; obfuscated `'Showing 1 change'.replace(...)` test assertion | Optional/Nit | **RESOLVED @1e05f3c** (response caps removed — rows serve as stored); was: filed 2026-10-04 (G4 code-reviewer; verifier confirmed no covered-behavior gaps) |
| 53 | **G2 revision ruling (decision 9, coordinator waiver)**: household's six mutating endpoints take Idempotency-Key but no client-supplied revision/If-Match — AGENTS.md law's CAS clause waived for this domain per dashboards-only precedent (only dashboard_api.py does If-Match; budget_commands.py:53 documents non-applicability; savings family bumps+exposes without client checks). Delegates bump `membership_revision` in-txn (probed 1→2→3); impact capped at undetected lost intent, no corruption (security 57/57 probes). **Trigger for follow-up CAS slice: household gains multi-writer pref editing or enters the sync matrix.** Also G2 Optionals: leave-with-no-household and join-while-already-in report `changed=True` (delegate truth; wire-reachable no-ops — consider changed=False); share-prefs dict lacks cardinality cap (#46 lesson, strings capped at 40); `_household_mutation_response` truncates affected_ids without the plan.py "N rows affected" wording; create caps name 120 vs response cap 160 (legacy >160-char name 500s GET — pre-existing exposure); household `request_hash` composition lacks a digest pin (savings family has one); `db.create_household` doesn't bump creator data_revision (legacy page compensates with q.bump_db_version; inert — unsynced surface); HouseholdPage busyScope single-slot allows concurrent per-member kicks (harmless); kickHouseholdMember skips encodeURIComponent (typed number, no behavior delta); non-owner invite regeneration = legacy parity nuisance-DoS inside trust boundary; last-member dissolution emits no `DELETE households` audit row | Required→waived (decision 9) / Optional | ruled + filed 2026-10-04 (G2 four-gate team; arch ruling accepted, security Required resolved by explicit waiver) |
| 54 | **SUPERSEDED for both settings PATCHes by NJO-10 (2026-12-27)**: they now require If-Match with the revision of the last GET (428/409), and check, write and bump share one transaction, which also closes the "spans 3 txns" Optional below. rates-refresh keeps the waiver: it sends no client values. **G3 revision ruling (decision 10)**: settings PATCH + rates-refresh carry Idempotency-Key but no client CAS — decision-9 waiver EXTENDED to the settings surface (single-writer data, `data_revision` bumped server-side in the wrapper write flow, same family precedent; same follow-up trigger class). Also G3 Optionals from four gates: rates dict cardinality cap missing (bounded in practice — service rejects non-supported codes, ≤11); display_name response field intentionally UNcapped (good direction vs household #53 500 — pin the asymmetry with a comment); SettingsPage cleared-rate input falls to generic 422 (server truth still surfaces; client polish); over-projection-fails-loud property untested (one-line model_validate canary pin would lock it); pin `_SETTINGS_VIEW_KEYS ⊇ _BOOTSTRAP_KEYS` superset invariant (arch ruling: keep the explicit allowlist model, do NOT derive from _BOOTSTRAP_KEYS — would invert layering); SettingsPage self-fetches CSRF via client.session() instead of the shell csrfToken prop (only page with a second token source — stale after shell re-login); refresh merge lacks isfinite re-check (pathological provider Infinity could enter stored map via legacy filter; contained by _valid_rate/get_rates); settings.update spans 3 txns (save_settings → update_user_display_name → bump; mid-batch failure engine-safe via post-commit latch but partially applied — combined delegate would be atomic); rates key allowlist gap at projection (stored currency_rates keys merge into GET rates unvalidated — legacy/sync-planted "FOOBAR" reflects; filter to SUPPORTED_CURRENCIES at projection); no magnitude bound on manual rates (1e308 accepted, overflows own money views; legacy parity; sanity clamp); refresh-failure message drops legacy trailing "Check your internet connection and try again." (decision-7-pinned first sentence only); naive-UTC rates_updated_at without designator; openapi docstrings mention credential words in prose | Required→waived (decision 10) / Optional/Nit | ruled + filed 2026-10-04 (G3 four-gate team; code-reviewer Required #1 EUR-rates-defect FIXED + RESOLVED-confirmed pre-commit) |
| 55 | G5 rewards: achieved custom-milestone progress bar renders un-coalesced live progress (legacy st.progress coalesces achieved→1.0 — client `ratio={achieved ? 1 : progress}` or server-side coalesce + pin); legacy standalone bonus banners unrendered ("🎁 Milestone bonus active this month" + queued-future-month caption — desktop shows only the inline "incl. +€X"); nits: test comment claims Z-suffix earned_at (SQLite strips tz — naive ISO, replace is a no-op), `tags=["rewards"]` cosmetic vs siblings, client.test.ts mock catalog_total 42 vs real 41; verifier-noted unpinned behaviors (next_hint exhaustion, best>current streak, custom fun_categories pool, saver_* % hints, cap-then-filter quirk, NaN fun_money guard) | Optional/Nit | achieved-progress coalescing RESOLVED @60c297a; bonus banners + nits still open; plus QA-4: 405 pin missing for PATCH on /rewards; was: filed 2026-10-04 (G5 verifier + code-reviewer) |
| 56 | **Wave 3 formal security gate PASSED (2026-10-04; auditors A+B both "No Critical or Required findings")**. Auditor A (sessions/CSRF/transport): 50-path route matrix — 36/36 mutating route-methods carry auth+CSRF; 21 GETs authed; /health nonsecret; sessions 256-bit token_urlsafe + monotonic TTL + hmac compare; exchange single-use bootstrap consumed atomically post-credentials; bcrypt cost 12 + dummy-hash timing defense + 5/60s login throttle; static traversal 8-encoding-proof; no CORS surface; hard-bound 127.0.0.1 + SO_EXCLUSIVEADDRUSE. Auditor B (authz/secrets/envelope/idempotency/injection): 62 cross-user probes 0 failures (expense/budget/term/dashboard/undo/audit/rewards/import all principal-scoped); settings canaries (smtp/gh/ai/imap enc + alert_email) leak NOWHERE incl. mobile /api/v2/bootstrap; **old Wave-2.5 finding (api.py raw HTTPException) RESOLVED in current tree** — domain/errors.py handlers registered on both apps, drift-guarded by test_error_envelope.py; idempotency: unique (actor,operation,key), key caps re-verified, NaN walled at transport, garbage replay → 409 UNKNOWN, no forbidden delegate patterns in consumers; injection: no client-influenced SQL, safe_load only, linear regexes, no shell=True, OCR loopback-validated. Gate Optionals: (A1) public /openapi.json + /docs + /redoc disclose schema to local processes — disable or session-gate; (A2) dead bearer channel fails closed (Device.id UUID vs int-only principal() → 422 always; require_csrf bearer branch unreachable — remove or support UUIDs); (A3) Cache-Control: no-store missing on authed GETs beyond /session + /bootstrap; (A4) no Host-header allowlist (DNS-rebinding defense-in-depth; safe today via cookie host-scoping + nonsecret unauth surface); (A5) registration username/email enumeration via distinct messages (auth.py:132-135; generic message or throttle; **RESOLVED for the desktop @NJO-49**); (A6) password change doesn't invalidate live sessions (**RESOLVED for the desktop @NJO-48**); (B1) atomic_update_setting_json interpolates `column` into SQL — safe (4 hardcoded call sites) but add identifier allowlist; (B2) dashboard/import garbage stored replay → raw RuntimeError 500 vs siblings' typed 409 UNKNOWN (on_unknown=None documented); (B3) = #49 TERM_RESTORE_OPERATION naming (dup) | gate passed; **A1 to A4, B1 and B2 are RESOLVED @NJO-61** (`tests/test_desktop_hardening.py`): no `/openapi.json`, `/docs` or `/redoc`; the desktop API takes the session cookie only; every `/api/` answer is `no-store`; a `Host` other than `127.0.0.1` or `localhost` gets 400 `HOST_INVALID`; the column must exist; a damaged stored result is 409 `IDEMPOTENCY_UNKNOWN_OUTCOME`; the later routes are checked in NJO-15; was: filed 2026-10-04 (Wave 3 auditors A+B) |
| 57 | **Wave 6 dashboard+travel pins regenerated @4d65f09 (62 tests); travel wire defects FIXED @99c2caf** ('nan' envelope_currency → 'EUR' via _currency() helper; totals now full-frame, limit caps rows only — legacy evidence app_pages/travel.py:161/179/193-198/215; RED-first, gate PASS). Remaining Wave-6 findings filed: dashboard created_at Z-suffix lost after PATCH (SQLite tz strip on reload; create keeps Python-side Z, updated_at re-set keeps Z — wire-shape inconsistency, candidate fix slice); dashboards have NO undo integration (services/undo.py zero dashboard refs; DELETE not undoable — design decision needed); drafts endpoint is STATELESS (generator only, no persistence/lifecycle — persisted-drafts would be a feature slice); drafts validate current_definition BEFORE the generator (broken layout 422s instead of reaching NEEDS_CLARIFICATION fallback — cosmetic); comparison/sort.direction exact-match enums while visualization/format accept aliases (frontend must send exact — flagged); test-file nits (unproven case-order comment, depth-comment arithmetic, _tmp_root vs tmp_path, 5× response.json()); _currency '' falsy-edge divergence vs dest_currency (unreachable today); >50-trip headline-vs-page paging note | Optional/Nit | created_at Z-suffix RESOLVED @1e05f3c (naive-UTC majority convention); dashboards-undo design + persisted-drafts feature + current_definition ordering + enum case asymmetry still open; was: filed 2026-10-04 (Wave 6 gates + fix gate) |

| 58 | **2026-10-04/05 batch wave record**: P1 @4742a7a · P2 @60c297a · P3 @1e05f3c · mobile #44 @989b9b9 · W7-T trip mutations @969f238 · foundation pins @add1031. QA verification swarm (8 scoped agents, QA-1…8): ALL CLEAN — zero refuted claims against any committed slice (G2/G3/G4/G5/Wave-3/Wave-6/docs/cross-slice each independently re-verified incl. live probes). **New Optionals filed this wave**: (a) travel residual read-brick class — TravelTrip envelope_currency/dest_currency caps 12 vs sync accepting 500 (sync's currency vocab check fires only on literal `currency` field), TravelTrip.id cap 64 vs sync client-minted unlimited (probe-pinned 500-char dest_currency → GET 500; sync-input-hardening class); (b) foundation migration coverage gap — _migrate add-lists omit is_deleted/deleted_at (expenses/income/savings/savings_accounts), savings_accounts.updated_at, trips participants/checklist json for very-old installs (gate statically confirmed; runtime 'no such column' risk); (c) post_monthly_interest soft-deleted marker rows suppress their month's posting forever (already-check ignores is_deleted while posted_val excludes deleted rows); (d) live-settle pin family should pin unconditionally-future maturities (convention; one test fixed @4742a7a); (e) interest queries lack (user_id, goal_name, date) composite index (desktop-scale trivial); (f) travel verifier's 7 uncovered behaviors (update-path >200 service-guard wording, empty-update message pin, participants stored-not-rendered pin, checklist junk-drop pin, cached-replay-after-out-of-band-delete, limit×mutation, 409 UNKNOWN latch pin); (g) W7-T misc — create accepts envelope_amount/currency that sync PATTERN-01 silently reprices, TravelPage UTC-vs-local +30/+37 drift, dest_currency selectbox + geocode flow absent from desktop create form (parity delta), markdown asterisks rendered literally, operation-scoped key-reuse docstring, read/write cap-consistency assertion test; (h) Wave-3 gate Optionals A1-A6/B1-B2 remain open (openapi/docs exposure, dead bearer channel, Cache-Control, Host allowlist, registration enumeration, password-change session invalidation, atomic_update_setting_json identifier allowlist, dashboard/import garbage-replay 500) | record + Optional | **Update 2026-12-28:** (a) the currency lengths are fixed by PR 41, the id length by PR 47; (g) the currency choice and the place search are done @NJO-45; (h) RESOLVED, see #56. (b) to (f) were not checked again; was: filed 2026-10-05 (wave gates + QA swarm) |
| 59 | **Sync evidence refreshed 2026-12-28 (NJO-8, NJO-22); replaces the earlier "sync matrix ALL-PASS" claim.** That claim missed three defects: unknown fields were rejected although the sync law requires forwarding; rows of a lost response were not sent again; stale edits after the first 500 queued changes overwrote PC edits. All three are fixed. The matrix, its limits (v3 is only simulated by its version number, no physical phone) and the recorded traffic are in `mobile/sync-transport.md` | Required (sync) | RESOLVED: `tests/test_sync_unknown_fields.py`, `tests/test_sync_cursor.py`, `protocol/golden/sync_matrix.json` + `mobile/core/test/sync.matrix.test.ts` |

## Pre-5D reviewer Optionals (filed pre-incident, still open)

read-helper placement for savings ORM reads; legacy inconsistent-triple compat-matrix
note; rename crash-window docstring sentence; e2e mirrored-constants convention;
oversized-key 400 + unbounded notes cap on savings bodies (security-auditor).

## Incident record

2026-09-07 ~22:56–23:04: external process deleted workspace, `.git` (never pushed),
`.venv`, and `~/.zcode` agent transcripts. Recycle Bin empty; no Defender detections
in visible window; Volsnap shadow-copy deletions at 22:50; no admin access to
investigate further. Salvage: `Temp\zcode_5d_salvage_full` (136 MB — disk survivors,
3 rollout transcripts, session DB, artifacts). Recovery workspace:
`Temp\zcode_5d_rebuild` (event extraction + reconstruction scripts + probes).
**User action items: push `restore/main` to origin (done 2026-12-27); admin-level
deleter investigation (no recorded result).**
