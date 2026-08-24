# Implementation State

## Current mission

Implement the approved local-first application plan across desktop, mobile, finance, OCR, dashboard/LLM, onboarding, portfolio, travel, filtering, and UI while preserving existing work and continuously verifying behavior.

## Current phase

Release 1.2.0 ready to record — the visible desktop redesign, feature surfacing, review, full tests, browser checks, packaged diagnostics, dependency audit, and corrected installer build are complete. Only the requested commit and immutable tag remain.

## What has already been completed

- Confirmed the user's installed app is not stale: the 1.1 source itself retained the previous visual shell. The release added functional period/panel behavior and minor component consistency, but no new desktop-wide page header, navigation identity, information hierarchy, or materially different theme.
- Localized the visual defect to the shared Streamlit layer: `.streamlit/config.toml` only changes a few palette values, `inject_mobile_css()` is mostly narrow-screen/form styling, individual pages still own inconsistent titles, and the dashboard renders several task panels before its period context and headline KPIs.
- Inspected the installed `%ProgramFiles%\ExpenseTracker` bundle and confirmed it contains the 1.1 dashboard period/custom-panel code, broker CSV importer, and travel period code. The installer is not serving stale source; the features are buried in the old interaction hierarchy.
- Confirmed the promised feature-surfacing gaps: AI dashboard panels appear only after a compatible Ask response and have no dashboard entry point; broker import is collapsed inside the old Portfolio page; Travel period controls live in the crowded global sidebar; RapidOCR/PP-OCRv6 runs transparently behind the existing receipt expander with no engine/status UI; OvisOCR2 is benchmark-only; ML changes are mostly evaluation/registry/backend behavior behind existing Forecast/Insights/Settings screens.
- Found a release-blocking OCR packaging bug: the installed bundle contains `ingestion/receipt/rapidocr_engine.py` but neither the `rapidocr` nor `onnxruntime` runtime package. Because the wrapper imports RapidOCR dynamically, PyInstaller did not discover it from the current spec; installed receipt scans therefore cannot use the advertised PP-OCRv6 path and fall back to Tesseract. The corrected release must collect both runtimes and prove the packaged engine imports/initializes.
- Repaired the OCR package manifest: PyInstaller now collects RapidOCR 3.9.2, ONNX Runtime, native libraries, and the PP-OCRv6-small model assets. A dedicated `--ocr-smoke` launcher diagnostic initializes the real engine; its two-test RED/green regression, combined launcher checks, source diagnostic, syntax check, and diff check pass. A fresh packaged diagnostic remains required after rebuild; expected uncompressed bundle growth is about 70 MiB.
- Recorded the corrected desktop release contract in ADR-030: Streamlit remains because it directly reuses the tested Python finance/ML services, but a feature is no longer considered shipped without a discoverable UI entry point, honest state, focused coverage, and packaged-runtime proof where applicable.
- Completed the visible Travel and Portfolio overhaul. Travel's Month/Quarter/Year/Custom filter, selected-period overview, and current-trip status/pacing now lead the page while configuration is secondary and collapsed. Portfolio now opens with market value/invested/gain/holding KPIs and persistent top-level import, trade, and refresh actions; broker import is no longer buried and the empty state leads directly to setup. Canonical travel proration/matching and portfolio FIFO/import calculations were not changed.
- Completed the visible dashboard/AI/ML slice. The full period selector now lives under the dashboard H1, KPIs render before task panels, the dashboard links directly to a safe three-recipe panel builder, saved-panel empty state is explicit, and a metadata-only Local intelligence card reports actual LLM/categorizer/forecast/anomaly readiness without loading or training models. Forecast readiness now requires a contiguous observed-month run rather than a misleading calendar span.
- Completed the local OCR product wiring. Settings now separates Local receipt OCR from optional cloud AI, defaults to packaged RapidOCR/PP-OCRv6-small, and offers OvisOCR2 only through a validated no-redirect loopback endpoint. Log expense opens its local scan surface by default and reports the actual engine/model. A browser/code review caught and repaired the compatibility façade so injected OCR runners now reach the receipt service instead of raising `TypeError`; nested settings saves preserve sibling dashboard/layout state.
- Real-browser verification confirmed the redesigned Dashboard, guided Ask panel builder, Portfolio import/trade empty state, main-content Travel filters, collapsed Travel settings, open local receipt scan, and independent Local receipt OCR settings. The pass caught and repaired stale Travel copy and the default-collapse mismatch that source tests missed.
- ADR-031 records the final OCR tier: bundled RapidOCR/PP-OCRv6-small remains the default, while OvisOCR2 is an explicit advanced user-provided loopback runner with redirects refused and no accuracy/default claim.
- The stable integrated Python suite is green at `1082 passed` with 234 existing warnings. A separate Luna High application review found two remaining release blockers: the pre-existing Dashboard Ask pill truncates the selected prompt to one character and Ask does not consume the handoff, while four theme keys are in Streamlit sections where they are ignored. Focused fixes are active; no other actionable application finding was reported.
- Repaired both final review findings: Dashboard now sends the full scalar Ask prompt, Ask consumes and clears it exactly once, and shared Streamlit 1.61 theme options live under the valid `[theme]` section. The final focused handoff/theme/release gate is `34 passed`; the post-fix full suite is `1086 passed` with 234 existing warnings.
- Installed `pip-audit` only in the ignored project virtual environment for the release check. The local environment audit completed against the live advisory service with `No known vulnerabilities found`.
- Captured a real-browser baseline showing the dashboard opens without an H1, with navigation and technical account/QR controls dominating the sidebar and Quick actions/allocation/automation preceding the selected-period KPI overview.
- The repository and approved plan were reviewed in detail.
- Product decisions were locked for finance semantics, period filtering, onboarding, portfolio imports, travel, custom AI panels, local OCR, UI posture, and mobile framework.
- The existing mobile TypeScript domain core has broad Python golden-fixture parity.
- `PROMPT.md`, `STATE.md`, and `DECISIONS.md` were initialized on 2026-08-23.
- Python dependency bounds now match the known-good MCP/Windows baseline, and pytest discovery is constrained to the intended test tree.
- Receipt OCR caching is bounded to 128 entries, stores only account-independent extraction data, and deep-copies cache boundaries.
- The mobile TypeScript source and test suite are type-clean; all 25 runtime/golden files pass.
- A read-only mobile audit confirmed that encrypted persistent storage is the first production blocker; the current app remains a memory-backed walking skeleton despite its broad domain-core parity.
- Ask mutation confirmation and redo now dispatch through the exact canonical AI mutation registry instead of service-name prefixes.
- Expo SDK 53→54 is complete with compatible React Native/React/TypeScript packages, a clean Doctor check, and a successful Android Hermes export.
- Expo SDK 54→55 is complete; Expo Doctor reports 20/20, TypeScript/parity remain green, and Android Hermes export succeeds.
- Expo SDK 55→56 compiled and passed all parity files; its Hermes V1 release blocker was resolved by the next upgrade.
- Expo SDK 56→57 is complete on Expo 57.0.15 / React Native 0.86.2 / React 19.2.3. Expo Doctor reports 21/21, TypeScript and all 25 mobile parity suites pass, and Android Hermes export succeeds.
- The Expo SDK 57 production audit has no high or critical advisories. Ten moderate transitive Expo CLI/tooling advisories remain; npm's forced remedy is an invalid downgrade to Expo 46, so they are tracked for upstream resolution.
- Mobile production wiring now opens a SQLCipher database, validates SQLCipher availability before schema access, applies WAL, and persists the local account, six ledger tables, and non-secret sync state.
- A 256-bit database key is generated with the platform CSPRNG and stored in SecureStore. The pairing token is device-bound in SecureStore; URL and outbox remain in the encrypted database.
- The database schema enforces one local account, uses bound values for all user data, validates dynamic sync-table names, and records schema version 1.
- The mobile test command now covers all 26 TypeScript runtime/parity files instead of only the money fixture.
- Opt-in biometric/device-passcode app entry is implemented independently of the SQLCipher key, so enrollment changes cannot strand the ledger.
- Camera QR pairing validates the desktop payload locally, rejects unsafe schemes/credentials/fragments, and requires an explicit Pair tap before contacting the endpoint.
- Expo Router now separates Ledger from Sync & Security while one root provider owns SQLCipher, account, biometric, ledger, and durable outbox state exactly once.
- Mobile light/dark surfaces reuse the desktop accent palette. The ledger quick-entry form now stacks on narrow screens and its mode selector scrolls horizontally.
- Fixed mobile net display double-negation, invalid negative edits for non-savings rows, and incorrect loan/holding editor labels found during the route split.
- TypeScript 6 now has explicit Node 22 test-runtime types instead of relying on transitive type packages.
- Python and TypeScript now share one validated half-open period contract for month, quarter, year, and custom ranges while retaining the existing month-bound helper APIs.
- Fixed spending comparisons including transactions on the next period's first day; the AI deterministic planner and planner prompt now generate exclusive end dates consistently.
- Dashboard Month, Quarter, Year, and Custom modes now drive one shared range across flow KPIs, prior-period comparisons, sparklines, budgets, category charts, trends, savings activity, and largest-expense rows.
- Custom periods prorate monthly budgets by covered calendar days. Live/current balance concepts remain explicitly outside historical filtering until valuation history exists.
- Dashboard percentage deltas now retain their direction instead of displaying every change as a positive absolute percentage.
- Onboarding now previews and atomically commits signed unallocated cash, savings goals, term deposits, current loan balances, and stock/ETF holdings instead of asking for an arbitrary first expense.
- Opening snapshots reconcile through one balancing adjustment under the existing cash invariant, create FIFO holding lots and optional price snapshots, complete onboarding in the same transaction, preserve existing rows, and are idempotent by user/key/payload hash.
- Fixed a cross-account cache privacy defect discovered by the full suite: recreated SQLite user IDs now receive a unique JavaScript-safe revision namespace and cannot inherit a prior account's process-wide cached reads.
- Corrected two stale test contracts: recurring board setup now invalidates the shared revision, and rejected sync creates are asserted in the API's `failed` collection.
- Portfolio buys, opening holdings, and FIFO sells now retain immutable transaction evidence while `Holding` remains the current-position projection.
- Generic and IBKR Activity CSV files are parsed locally into deterministic previews with rejected, unsupported, duplicate, and conflicting rows called out before writes.
- Broker imports commit accepted trades atomically, retain per-trade FX and FIFO allocations, count fees once, preserve the unallocated-cash invariant, and are idempotent across file retries and broker execution IDs.
- Broker execution identities are canonicalized consistently across preview and commit, so whitespace/case-only retries cannot duplicate holdings or cash. Manual-sale idempotency includes execution price, allowing legitimate same-day equal-quantity fills at different prices.
- The portfolio page now leads with file import, exposes transaction evidence and open-lot detail, disables direct quantity edits, and keeps full-sale evidence after the aggregate holding closes.
- Removed the UI path that booked estimated unrealized tax as income/cost basis. Manual sales now record explicit broker-withheld EUR tax; the page labels transaction output as evidence rather than filing logic.
- Receipt validation now terminates oversized, invalid, and decompression-bomb inputs before any fallback; Tesseract uses its own killable subprocess timeout instead of an orphanable worker thread.
- RapidOCR initialization is concurrency-safe, current 3.9.2 structured output is normalized correctly, detected boxes are grouped into real text lines, and glued ISO date/time text is repaired before extraction.
- Raw receipt cache entries now expire after 15 minutes while retaining the existing 128-entry bound and account-independent data contract.
- The receipt service accepts any backend returning the shared `OCRDocument` shape with cache identity separated by engine/model version.
- `qa/bench_ocr.py` now measures field accuracy, reconciliation, confidence failures, engine/model identity, and p50/p95 latency on the committed five-receipt corpus.
- Measured Tesseract versus PP-OCRv6-small locally. PP-OCRv6 raised total accuracy from 60% to 100% and all-critical accuracy from 40% to 60%; merchant/Cyrillic recognition and calibration remain the limiting factors.
- Added a strictly loopback OvisOCR2/vLLM benchmark adapter. It cannot send receipt images off-device and is not enabled in production until it passes the recorded gates.
- Ask-your-data category and merchant charts now render correctly instead of being silently discarded by the series-only page renderer.
- A visible validated Ask chart can be explicitly saved as one of three fixed dashboard recipes: spending trend, category spending, or top merchants.
- Custom panels are capped at eight, owner-scoped, idempotent, removable, collapsible, and follow the dashboard's Month/Quarter/Year/Custom period. Stored specs reject unknown fields, unsafe titles, arbitrary recipes, and non-dashboard period modes.
- Custom panel order is owner-scoped and atomically movable one slot at a time; invalid IDs/directions and boundary moves are safe no-ops. Every panel explicitly identifies itself as live and tied to the selected dashboard period.
- Travel now has Month, Quarter, Year, and Custom filtering under the canonical half-open period contract. Its annual budget is prorated exactly by covered calendar days, including leap years and cross-year custom periods.
- Travel category matching is centralized and owner taxonomy-friendly; overlapping whole-category/subcategory selections never double-count.
- Fixed trip status and pacing defects: upcoming expenses no longer appear as spent-to-date, past trips use their full window, non-travel rows are excluded, zero-spend days remain visible, and the ideal line starts at zero using the full planned-trip daily rate.
- Over-budget travel periods and trip envelopes now communicate the overage instead of clamping the visible remainder to zero.
- Fixed Sync v3 large-history truncation with server-owned per-table keyset cursors. Timestamped membership is frozen at page zero, continuation pages cannot replay changes, out-of-order/expired pages fail closed, and the trusted device cursor advances to the snapshot cutoff only after the final page.
- The mobile client now merges every snapshot page for both pulls and pushes, refuses to mark an over-limit incomplete snapshot as synced, and retains its durable outbox until the complete snapshot applies.
- Pairing now validates the authenticated bootstrap before persisting the token/URL, preventing a partial or incompatible pairing from surviving restart.
- Sync bootstrap context now persists in the encrypted local KV and restores only with a valid paired token: server revision/time, settings, effective taxonomy, and rates are available to every mobile route.
- Sync & Security visibly reports the restored PC data context instead of reducing bootstrap to a transient toast/status string. Corrupt cached bootstrap JSON fails closed to an empty context.
- Mobile sync is overlap-safe and runs when a paired, unlocked app returns to the foreground. Manual pull/push controls disable while busy, failures preserve the outbox/cursor, and the last successful sync time persists across restart.
- Mobile navigation now follows Home / Track / Plan / Insights / Data. Home and Insights compute from the encrypted local ledger, Plan groups savings/term/debt/assets and synced travel settings, Track retains complete offline editing, and Data owns sync/security.
- Mobile accessibility now names amount/category/record fields, month navigation, tab destinations, editable rows, headers, and metric summaries. Financial deletion requires an explicit destructive confirmation instead of acting on one tap.
- The mobile bootstrap endpoint now returns an explicit non-secret settings allowlist; encrypted API, SMTP, GitHub, and IMAP credentials cannot cross the phone trust boundary.
- Biometric locking now prevents ledger/account/bootstrap/conflict state from loading or remaining exposed before unlock, relocks on backgrounding, suppresses foreground sync while locked, and retains the outbox if a running sync is interrupted by relock.
- Mobile conflict cards now show bounded, stable per-field Device-versus-PC values before resolution. Nested/untrusted payloads are depth, key, field-count, and text-length limited; resolution controls have explicit accessibility labels.
- Mobile outbox entries now carry local generations. A successful push acknowledges only the exact drained generation, preserves/remaps a newer replacement, and reapplies newer queued fields after the server snapshot so edits made in flight cannot disappear.
- Conflict resolution now conditionally claims the unresolved row and performs any validated Device write, audit, revision bump, and resolution in one transaction. Exactly one concurrent resolver wins; validation failure rolls everything back.
- Backdated portfolio buys no longer overwrite newer quote/date state. Reused execution keys are idempotent only for an exact canonical retry; changed quantity, price, fees, FX, or other financial identity is rejected before mutation.
- The canonical `.venv` was recreated with portable Python 3.12.13 and the pinned runtime/dev/build dependencies; Streamlit 1.61.1 discovery now succeeds.
- Windows run/build scripts validate and invoke a repo-local interpreter, using `uv pip --python` when available instead of silently using a broken or global Python.
- PyInstaller rebuilt the current desktop executable and Inno Setup 6.7.3 produced the 1.1.0 installer. The downloaded compiler was Authenticode-valid for Pyrsys B.V.
- Real-browser verification with isolated data confirmed Dashboard periods, Portfolio import, Travel periods, and the deterministic Ask chart dashboard-save action. No browser console errors occurred; Vega emitted non-blocking version/empty-series warnings.

## What is still TODO

- Native-device-only follow-up remains for OS-scheduled background delivery and encrypted live-database import/recovery; foreground/manual sync and Android no-backup remain the safe release behavior until those gates can run.

## Important decisions

- Preserve the current dirty worktree; never reset or overwrite unrelated edits.
- Keep Streamlit on desktop and Expo/React Native on mobile.
- Replace the mobile plan's `op-sqlite` choice with first-party `expo-sqlite` SQLCipher after the Expo upgrade.
- Keep the existing available-cash invariant; do not introduce a universal double-entry ledger.
- Custom LLM panels use validated declarative specs only—no generated code or SQL.
- CPU OCR is the baseline; large document VLMs are optional, benchmark-gated GPU fallbacks.
- Use additive expand/migrate/contract changes and retain protocol compatibility during migration.
- Reuse existing project primitives before adding dependencies or abstractions.
- Keep the database key independent from biometric enrollment so a biometric change cannot destroy access to financial data; use a separate app-entry gate.
- Disable Android automatic backup until explicit encrypted backup export/import exists, avoiding restore of an encrypted database without its Keystore key.

## Files changed

- `PROMPT.md` — added immutable verbatim task record.
- `STATE.md` — added live execution checkpoint.
- `DECISIONS.md` — added architecture decision record.
- `requirements.txt` — pinned MCP and the Windows runtime dependency.
- `pytest.ini` — constrained test discovery and moved pytest cache under `.tmp`.
- `ingestion/receipt/service.py` — isolated and bounded receipt cache.
- `tests/test_ocr_documents.py` — added cross-user/mutation/eviction cache regressions.
- `mobile/core/src/budgets.ts` and `mobile/core/src/milestones.ts` — corrected source typings without changing calculations.
- `mobile/core/test/ask.golden.test.ts`, `mobile/core/test/term.golden.test.ts`, and `mobile/core/test/travel.golden.test.ts` — corrected fixture typings.
- `ai/tool_registry.py` and `app_pages/ask.py` — added exact confirmed-mutation dispatch shared by confirm/redo.
- `tests/test_agent_mutations.py` — added prefix-bypass regression.
- `mobile/package.json` and `mobile/package-lock.json` — upgraded through Expo SDK 57 and added module/typecheck/doctor metadata.
- `mobile/app.json` — generated Expo plugin configuration required by the newer SDK.
- `mobile/tsconfig.json` — added explicit Node types for the Node-driven golden suite.
- `mobile/plan.md` — replaced the stale op-sqlite decision with first-party expo-sqlite SQLCipher.
- `mobile/src/sqliteStore.ts` — added the SQLCipher schema and complete `LocalStore`/durable-KV implementation.
- `mobile/src/devicePersistence.ts` — added CSPRNG key creation, SecureStore secret handling, and production database bootstrap.
- `mobile/src/store.ts` and `mobile/src/persist.ts` — retained memory test doubles while removing process-memory production wiring.
- `mobile/App.tsx` — waits for encrypted storage and restores persisted account, ledger, pairing, and outbox state.
- `mobile/app.json` — enables SQLCipher/SecureStore native plugins and disables unsafe automatic Android restore.
- `mobile/src/pairing.ts` — validates scanned desktop pairing payloads without network side effects.
- `mobile/App.tsx` — adds opt-in app locking and QR pairing while retaining manual pairing.
- `mobile/src/AppProvider.tsx` — centralizes one-time persistence, security, account, ledger, and sync/outbox ownership above routes.
- `mobile/app/` — adds Expo Router root gates plus Ledger and Sync & Security tabs.
- `mobile/src/theme.ts` — adds shared desktop-aligned accents and light/dark mobile surfaces.
- `mobile/App.tsx` — is now the ledger-only route with responsive entry layout and corrected net/edit behavior.
- `mobile/package.json` and lockfile — add the SDK-matched Expo Router/native navigation peer set and switch to the Router entry.
- `.gitignore` — excludes generated Expo native projects.
- `domain/periods.py` and `mobile/core/src/periods.ts` — add the canonical half-open month/quarter/year/custom period contract.
- `services/finance_queries.py` and `mcp_server.py` — remove duplicate period parsing and delegate to the domain contract.
- `ai/router.py`, `ai/prompts.py`, and `ai/tool_registry.py` — align spending comparison planning, execution, and provenance with exclusive end dates.
- `tests/test_period_contract.py` and `mobile/core/test/periods.test.ts` — pin cross-boundary and constructor behavior.
- `app_pages/dashboard.py` — replaces the year/all-month slider with canonical Month/Quarter/Year/Custom selection and consistent period consumers.
- `tests/test_app_smoke.py` — exercises all four dashboard period modes through Streamlit's real page harness.
- `services/commands.py` — adds validated preview and atomic/idempotent opening-snapshot commands without a new balance table.
- `onboarding.py` — replaces first-expense setup with editable opening-position tables, reconciliation preview, and explicit confirmation.
- `tests/test_opening_snapshot.py` — covers reconciliation, terms, loans, holding lots/prices, retries, conflicts, preservation, validation, and rollback.
- `tests/test_app_smoke.py` — also verifies onboarding preview and confirmation through the real Streamlit harness.
- `db.py` — seeds new-account cache revisions uniquely so deleted/recreated user IDs cannot collide.
- `tests/test_cache_revision.py` — pins distinct cache namespaces across account recreation.
- `tests/test_recurring_board.py` and `tests/test_savings.py` — align fixtures/assertions with production cache and sync result contracts.
- `db.py` — adds immutable portfolio transaction evidence and account-cleanup/read support.
- `services/portfolio_commands.py` — records transaction evidence for manual buys/sells and accepts explicit broker withholding.
- `services/commands.py` — gives opening holdings transaction provenance.
- `services/portfolio_import.py` — adds pure generic/IBKR previews and atomic, idempotent FIFO import commits.
- `app_pages/portfolio.py` — adds file-first import, evidence/lot views, and removes misleading tax-accrual booking.
- `tests/test_portfolio_import.py` and `tests/test_portfolio_transactions.py` — cover parser safety, rollback, dedupe/conflicts, FIFO, FX, fees, evidence, and cash invariants.
- `services/portfolio_commands.py`, `tests/test_portfolio_import.py`, and `tests/test_portfolio_transactions.py` — canonicalize execution IDs and distinguish same-day manual fills by price with cash/integrity regressions.
- `tests/test_ui_kit.py` — updates the portfolio panel contract after removing the tax-booking panel.
- `ocr.py` — validates Tesseract inputs and uses a child-process timeout that can terminate work.
- `ingestion/receipt/rapidocr_engine.py` — adds singleton-safe initialization and RapidOCR 3.9.2 output/line normalization.
- `ingestion/receipt/service.py` — adds terminal upload validation, cache TTL/model identity, backend injection, and date/time text normalization.
- `ingestion/receipt/ovisocr2_engine.py` — adds the loopback-only optional OvisOCR2 benchmark adapter.
- `qa/bench_ocr.py` — adds the runnable receipt-model benchmark.
- `reports/ocr-model-evaluation.md` — records measured baselines, candidates, thresholds, and the selected local tiers.
- `tests/test_ocr.py`, `tests/test_ocr_documents.py`, and `tests/test_ocr_benchmark.py` — pin timeout, validation, cache expiry, concurrency, adapter, output-shape, and benchmark behavior.
- `services/dashboard_panels.py` — validates and atomically persists bounded declarative panel recipes inside the existing UI-layout document.
- `app_pages/ask.py` — fixes attached breakdown-chart rendering and adds explicit save-to-dashboard actions for allowlisted chart results.
- `app_pages/dashboard.py` — renders saved recipes from the page's canonical selected-period expense data and supports collapse/removal.
- `tests/test_dashboard_panels.py` and `tests/test_ask_inline_chart.py` — cover trust-boundary rejection, ownership, bounds, idempotency, deletion, tool conversion, and the breakdown-render regression.
- `services/dashboard_panels.py`, `app_pages/dashboard.py`, and `tests/test_dashboard_panels.py` — add validated persistent panel ordering, live-period provenance, and boundary/cross-owner regressions.
- `services/travel_queries.py` — centralizes period-aware travel row selection, totals, trip cutoffs, and complete daily pace series.
- `utils.py` — delegates legacy travel helpers to the canonical travel query service.
- `app_pages/travel.py` — adds four period modes, prorated period budgets, signed balance status, correct spent-to-date semantics, and corrected trip pace charts.
- `tests/test_travel_periods.py`, `tests/test_fun_travel.py`, `tests/test_travel_planner.py`, `tests/test_app_ui.py`, and `tests/test_app_smoke.py` — verify period boundaries, category overlap, future exclusion, zero-day pacing, trip rendering, and all period modes.
- `sync_core.py` and `api.py` — add bounded read-only snapshot continuation pages and final-page-only server cursor advancement.
- `mobile/src/syncClient.ts` and `mobile/src/AppProvider.tsx` — request and merge explicit pages on pull/push, fail closed at the page bound, and validate bootstrap before persisting pairing.
- `tests/test_sync.py`, `tests/test_api.py`, and `mobile/core/test/sync.transport.test.ts` — pin disjoint pages, cursor timing, continuation write rejection, client merge behavior, and incomplete-snapshot failure.
- `sync_core.py`, `api.py`, and `db.py` — replace mutable offset paging with frozen server-owned keyset sessions, final-cutoff cursor advancement, and a secret-safe mobile bootstrap allowlist.
- `tests/test_sync.py` and `tests/test_api.py` — prove concurrent edits are deferred without skips, continuation cursors cannot be forged/reordered, and encrypted settings never leave bootstrap.
- `mobile/src/persist.ts`, `mobile/src/AppProvider.tsx`, and `mobile/app/(tabs)/sync-security.tsx` — persist/restore bootstrap context, refresh it after complete sync, expose it app-wide, and display revision/taxonomy/rate context.
- `mobile/core/test/bootstrapStore.test.ts` — verifies restart round-trip, clearing, and corrupt-state fallback.
- `mobile/src/persist.ts`, `mobile/src/AppProvider.tsx`, and `mobile/app/(tabs)/sync-security.tsx` — also persist last-success time, serialize foreground/manual sync through one lock, and expose accessible busy/status feedback.
- `mobile/app/(tabs)/home.tsx`, `plan.tsx`, `insights.tsx`, `_layout.tsx`, and `mobile/app/index.tsx` — implement the five-part information architecture using existing local/bootstrap sources.
- `mobile/App.tsx` — adds semantic labels/roles and destructive confirmation to the offline ledger editor.
- `mobile/src/AppProvider.tsx` — gates protected provider data and sync acknowledgement on unlock and relocks biometric-enabled apps when backgrounded.
- `mobile/src/conflictPresentation.ts`, `mobile/app/(tabs)/sync-security.tsx`, and `mobile/core/test/conflictPresentation.test.ts` — add bounded, accessible conflict comparisons before resolution.
- `mobile/core/src/outbox.ts`, `mobile/src/AppProvider.tsx`, and `mobile/core/test/outbox.test.ts` — add generation-aware acknowledgements, ID-remap retention, and snapshot protection for edits made during a push.
- `db.py`, `api.py`, and `tests/test_conflicts_api.py` — make conflict claiming/device application/resolution atomic and prove one concurrent winner plus validation rollback.
- `tools/golden_gen.py` — aligns deterministic portfolio-sale fixture lookup with the price-bearing production idempotency reference.
- `build_exe.bat`, `run_server.bat`, and `run_server.ps1` — validate/recreate repo-local Python and invoke runtime/build tools through it.
- `ExpenseTracker.spec` — keeps optional local-AI packaging optional without weakening required dependency collection.
- `launcher.py` — forces packaged Streamlit production mode and gives windowed Uvicorn a bounded local rotating log.
- `tests/test_launcher_runtime.py` — covers real Streamlit flag parsing and real Uvicorn logging configuration with absent console streams.
- `installer.iss` — sets the desktop installer version to 1.1.1.
- `tests/test_windows_launchers.py` — prevents fallback to broken historical/global interpreter paths.
- `README.md` — documents 1.1 behavior, the 1.1.1 startup repair, local API diagnostics, environment repair, and rebuilding/reinstalling.
- `requirements-ai.txt` — uses the canonical repaired `.venv` in optional local-AI setup guidance.
- `mobile/App.tsx`, `mobile/core/src/merge.ts`, `mobile/core/src/pushmap.ts`, `mobile/src/AppProvider.tsx`, `mobile/core/test/holdingOutbox.test.ts`, and `mobile/core/test/appProvider.tombstone.test.ts` — synchronize holding CRUD without guessing desktop quantity and apply server deletion markers without resurrecting local rows.
- `DECISIONS.md` — records the validated local-interpreter, host-policy, mobile snapshot-deletion, and packaged-runtime decisions.
- `DECISIONS.md` — also records the user-visible release contract and the measured threshold for reconsidering Streamlit.
- `DECISIONS.md` — also records the selectable-but-benchmark-gated OvisOCR2 trust boundary.
- `app_pages/travel.py`, `app_pages/portfolio.py`, and `tests/test_travel_portfolio_ui.py` — implement and verify the overview-first Travel/Portfolio information hierarchy.
- `app_pages/dashboard.py`, `app_pages/ask.py`, `insights.py`, and `tests/test_ai_dashboard_repair.py` — surface safe AI panels and honest local intelligence/readiness in the primary workflow.
- `app_pages/settings_ai.py`, `app_pages/log_expense.py`, `ingestion/receipt/ovisocr2_engine.py`, `ocr.py`, `tests/test_local_ocr_ui.py`, and `tests/test_ocr.py` — expose, secure, persist, and verify selectable local OCR runners end to end.

Release source and documentation are prepared as one reviewed commit; generated environments and build outputs remain ignored.

## Tests run

- `38 passed` — `tests/test_ai_safety.py`, `tests/test_agent_mutations.py`, and `tests/test_proposal_confirm.py` using the bundled Python runtime with the existing site-packages.
- `55 passed` — focused OCR suite covering the cache isolation change.
- TypeScript `tsc --noEmit` passes.
- All 25 mobile core runtime/golden test files pass.
- Root pytest collection is constrained to 941 intended tests. MCP/service-smoke collection still requires the newly pinned Windows dependency to be installed.
- `51 passed` — focused AI safety, mutation, proposal-confirmation, and AppTest suite after exact dispatch.
- Expo Doctor SDK 54: `18/18 checks passed`.
- Expo SDK 54 Android Hermes export succeeded (`1.81 MB` bundle).
- Expo SDK 55 Android Hermes export succeeded (`1.8 MB` bundle).
- Expo SDK 56 Android Hermes export succeeded (`1.7 MB` bundle); its Doctor release blocker was resolved by SDK 57.
- Expo Doctor SDK 57: `21/21 checks passed`.
- Expo SDK 57 Android Hermes export succeeded (`1.5 MB` bundle).
- After persistence integration, `npm test` passes TypeScript plus all `26/26` mobile test files.
- After biometric/QR integration, `npm test` passes TypeScript plus all `27/27` mobile test files.
- Expo Doctor after persistence integration: `21/21 checks passed`.
- Android Hermes export after persistence integration succeeds (`1.6 MB`).
- Android prebuild confirms `expo.sqlite.useSQLCipher=true` and `android:allowBackup=false` in generated native configuration.
- Router/security integration: `npm test` passes all `27/27` files, Expo Doctor reports `21/21`, Android prebuild retains SQLCipher/camera/no-backup flags, and Router Hermes export succeeds (`2.9 MB`).
- Period contract integration: `65 passed` across focused Python period/AI suites; mobile TypeScript and all `28/28` test files pass.
- Dashboard period adoption: `61 passed` across period, AppTest smoke/UI, allocation, UI-kit, planner, and AI evaluation suites.
- Opening snapshot: `8 passed` across command reconciliation/rollback and onboarding/AppTest navigation checks.
- Intermediate full host-verifiable suite after period work: `970 passed` with two stale baseline test failures, both subsequently diagnosed and corrected.
- Current full host-verifiable suite: `978 passed` with zero failures (`tests/test_mcp.py` and `tests/test_service_smoke.py` excluded only because of the recorded Windows runtime dependency blocker).
- Portfolio focused gate: `62 passed` across import, transactions, FIFO sales, snapshots, onboarding, real Streamlit smoke/UI, and shared UI-kit tests.
- Current full host-verifiable suite after the portfolio slice: `991 passed`, zero failures, and 189 existing warnings (`tests/test_mcp.py` and `tests/test_service_smoke.py` remain excluded only for the recorded Windows runtime dependency blocker).
- OCR focused gate: `68 passed` across extraction, documents, benchmark, and real receipt-review flows.
- Local benchmark, Tesseract: merchant 80%, total 60%, date/currency 100%, all-critical 40%, reconciliation 60%, 3 wrong-high-confidence, p50 177 ms, p95 869 ms.
- Local benchmark, PP-OCRv6-small: merchant 60%, total/date/currency 100%, all-critical 60%, reconciliation 60%, 2 wrong-high-confidence, p50 219 ms, p95 1,278 ms including cold start.
- Current full host-verifiable suite after OCR hardening: `1000 passed`, zero failures, and 189 existing warnings (`tests/test_mcp.py` and `tests/test_service_smoke.py` remain excluded only for the recorded Windows runtime dependency blocker).
- Declarative dashboard-panel focused gate: `20 passed` across panel validation/storage, Ask chart rendering, and all four real dashboard period modes.
- Travel focused gate: `29 passed` across period queries, legacy pools, trip CRUD/adapters, real trip rendering, and UI-kit checks; the dedicated four-mode AppTest gate also passes (`5 passed` with pure travel-period tests).
- Sync pagination gate: `48 passed` across Python API/core/v3/resurrection tests; mobile TypeScript plus all `30/30` test files pass.
- Bootstrap persistence gate: mobile TypeScript plus all `31/31` test files pass.
- Foreground sync gate: mobile TypeScript plus all `32/32` test files pass.
- Five-tab/accessibility gate: mobile TypeScript plus all `32/32` test files pass; Expo Doctor `21/21`; Android Hermes production export succeeds (`2.9 MB`).
- Pre-adversarial-review full host-verifiable suite: `1014 passed`, zero failures, and 189 existing warnings (`tests/test_mcp.py` and `tests/test_service_smoke.py` excluded only for the recorded Windows runtime dependency blocker).
- Sync/bootstrap hardening gate: `51 passed` across API, core, v3, and resurrection tests, including the mid-pagination concurrent-edit regression and bootstrap secret-denial test.
- Biometric-gate worker verification: mobile TypeScript passes and all `32/32` mobile tests pass; integration rerun remains in the final gate.
- Post-integration focused Python gate: `60 passed` across dashboard panel ordering/all period modes and API/core/v3/resurrection sync hardening.
- Mobile conflict/security integration: TypeScript passes and all `35/35` mobile test files pass.
- Final finance/period adversarial gate: `45 passed`; two portfolio idempotency defects were fixed and no further high/medium invariant, period, FIFO, or travel defect was found.
- Final mobile production gates: TypeScript and all `35/35` tests pass; Expo Doctor reports `21/21`; Android Hermes production export succeeds with a `2.9 MB` bundle.
- Final full host-verifiable run: `1019 passed`, one failure, and 189 existing warnings. The sole failure is `test_golden_fixtures_match_current_engine` reporting `protocol/golden/money.json` drift; a bounded Luna High root-cause fix is active.
- Golden fixture repair: two fresh renders were byte-identical, two `--check` runs pass, and the focused golden suite is `26 passed`; the canonical JSON artifact did not change.
- Final full host-verifiable suite after the repair: `1020 passed`, zero failures, and 189 existing warnings (`tests/test_mcp.py` and `tests/test_service_smoke.py` excluded only for the recorded Windows runtime dependency blocker).
- Final read-only late-diff audit found four actionable issues despite green tests: a P1 mobile outbox acknowledgement lost-update race, P1 non-atomic conflict resolution, P2 backdated-buy quote regression, and P2 silent changed-payload dedupe. Bounded fixes are active; no P0 finding.
- Late-integrity focused gates: mobile TypeScript plus `38/38` tests; portfolio `20 passed`; conflict/core sync `41 passed` including repeated concurrent winner/loser resolution.
- Post-fix full host-verifiable suite: `1027 passed`, zero failures, and 189 existing warnings (`tests/test_mcp.py` and `tests/test_service_smoke.py` excluded only for the recorded Windows runtime dependency blocker).
- Post-fix Android Hermes production export succeeds (`2.9 MB`); Expo Doctor remains `21/21` because dependencies/config did not change after its final run.
- Post-fix read-only Luna High review confirms all four late P1/P2 scenarios are closed and found no new actionable P0–P2 issue.
- Travel/Portfolio visual slice: initial focused RED had 3 expected failures; the completed focused/regression gate is `34 passed`, the page smoke gate is `3 passed`, and syntax/diff checks pass.
- AI/dashboard slice: initial focused RED had 3 expected failures; the completed focused gate is `38 passed`, the dashboard/UI gate is `21 passed`, and syntax/diff checks pass.
- Local OCR slice: RED-first coverage was added; the final focused OCR/UI gate is `61 passed`, including a real injected-runner façade regression, and syntax/diff checks pass.
- MCP helper re-export verification remains part of the known Windows-runtime collection blocker (`pywintypes`); its implementation delegates directly to the tested canonical helper.
- Production dependency audit at SDK 57 reports 10 moderate and zero high/critical transitive advisories; the proposed forced fix would incorrectly downgrade Expo and was not applied.
- Production dependency audit at SDK 54 reports 7 moderate and 9 high transitive advisories; npm identifies Expo SDK 57 as the non-breaking-upgrade target within the approved plan.
- Planning baseline: 957 Python tests passed with two known failures when MCP/service-smoke environmental tests were excluded.
- Planning baseline: all 19 mobile runtime golden files passed; TypeScript compilation had three test typing failures.
- Release environment gate: source `launcher.py --smoke`, PowerShell parsing, Streamlit discovery, and the Windows-launcher regression pass.
- Release full Python gate in the repaired canonical environment: `1057 passed`, zero failures, and 234 warnings; MCP/service tests are included.
- Release mobile gate: TypeScript passes and all `41/41` mobile runtime/parity tests pass, including executable tombstone, holding-outbox, and create-then-delete regressions.
- Release packaging gate: PyInstaller completed; Inno Setup 6.7.3 emitted `dist/installer/ExpenseTracker-Setup.exe` with product version 1.1.0 and SHA-256 `FF70E3B951CBC8ED7826D3836DADD6DE3426E8F128F3AB6F8AF13552AEC8476D`.
- Release browser gate: isolated login, dashboard periods, portfolio import, travel periods, and Ask chart save action verified; no console errors.
- Final staged review found and repaired mobile sync blockers: pulled tombstones now delete local rows, zero-position holdings remain deleted after pull, holding create/update/delete mutations enter the durable outbox, mobile edits do not overwrite unknown desktop position fields, and create-then-delete retains the server-required symbol. Executable regressions, the full mobile suite, and TypeScript checks pass.
- Post-install hotfix on 2026-08-24: PyInstaller relocates Streamlit outside a `site-packages` path (making its hidden `global.developmentMode` default true), so the packaged child now explicitly disables that mode before applying its fixed port. When a windowed executable exposes no console streams, only the packaged API child swaps Uvicorn's console logging for a bounded rotating file. The two focused tests were observed RED before the fix and the launcher gate is now `7 passed`; source `--smoke` exits zero.
- Hotfix full Python gate: `1059 passed`, zero failures, and 234 warnings before packaging.
- Hotfix review gate: revised launcher/runtime tests were approved with no P0-P2 findings after bounded file diagnostics, real Uvicorn configuration coverage, and complete global/logger-state restoration were added.
- Hotfix packaged gate: PyInstaller completed; the v1.1.1 executable passes `--smoke`, packaged Streamlit returns HTTP 200 from `/_stcore/health`, and the windowed packaged API returns HTTP 200 from `/health`.
- Hotfix final full Python gate: `1059 passed`, zero failures, and 234 warnings after the reviewed runtime logging adjustment.
- Hotfix installer gate: Inno Setup 6.7.3 emitted `dist/installer/ExpenseTracker-Setup.exe` with product version 1.1.1, size 165,217,109 bytes, and SHA-256 `C344A58C16261D876F109654F015806303AF43BE421671F1F60420F31492C3EB`.
- Desktop UI shell slice: added one routed page header with Material icon/title/description, removed legacy page H1s (including delegated Insights and Bank import renderers), grouped sidebar secondary controls, and moved dashboard period context/KPIs ahead of detail panels. Focused UI/AppTest gate: `36 passed`.

## Blockers

- The installer and executable remain unsigned; distribution to policy-enforced machines may require signing by a trusted publisher rather than disabling host security policy.
- No Java/Android SDK, emulator, or device is available on this host, so an APK/native runtime restart test cannot be completed locally. Prebuild, Doctor, TypeScript, Node parity, and Hermes bundling are green.
- Encrypted mobile import is intentionally not implemented against an untestable live-database replacement path. Export/import must prove wrong-passphrase rejection, atomic replacement, and recovery on a native device before automatic Android backup can be enabled.

## Exact next action

Create the requested release commit, then create and verify the immutable annotated `1.2.0` tag.

## 1.2.0 packaged release verification — 2026-08-24

- PyInstaller rebuilt the corrected desktop package successfully.
- Packaged `--smoke` and `--ocr-smoke` both exit zero; RapidOCR and ONNX Runtime are present.
- The packaged Streamlit `/_stcore/health` endpoint returns HTTP 200.
- The packaged phone-sync `/health` endpoint returns HTTP 200 with protocol version 3 when its Windows profile/log directory is redirected to the isolated writable test directory. The earlier failure was the workspace sandbox denying `%LOCALAPPDATA%`, not an application defect.
- Inno Setup 6.7.3 successfully emitted `dist/installer/ExpenseTracker-Setup.exe` for version 1.2.0.
- Installer size: 234,992,999 bytes.
- Installer SHA-256: `832AF14668E7DF9131537A4F441D0EAA0C6F65899FDFBE2D638F26D31EF4A0C2`.
- Packaged executable SHA-256: `ABDDFD5997CA4071D8BC910BE9F7329F46EE7914E592ED6AA953CD9BF1709593`.
- Final Python suite: `1086 passed`, zero failures, 234 warnings.
- Dependency audit: `pip-audit --local` reports no known vulnerabilities.
- All exact packaged test PIDs were stopped; no ExpenseTracker process or port 8502 listener remains.
- A second silent installer run was intentionally skipped because the stable Inno `AppId` could rewrite the user's existing uninstall registration even with an alternate target directory; the compiled payload itself was tested directly.
- The exact staged release diff passes `git diff --cached --check`; the staged secret scan found zero matches.
