# Architecture Decisions

## ADR-001 — Preserve the current application frameworks

**Decision:** Keep Streamlit for desktop and Expo/React Native for mobile.

**Alternatives considered:** Desktop web rewrite, Flutter mobile rewrite, native iOS/Android applications.

**Reason:** The existing code, command services, sync protocol, and Python/TypeScript golden parity are valuable working assets. Rewrites would delay the requested product improvements without solving a demonstrated framework limitation.

**Status (2026-12-28):** The desktop part is replaced by ADR-034 and ADR-035: the React desktop app (`desktop_ui/`, `server/desktop/`) uses the same Python services, and the Streamlit app is removed. No ADR records why the React app was started. The mobile part is unchanged.

## ADR-002 — Available cash remains a virtual sources-minus-uses invariant

**Decision:** Keep the existing unallocated-funds calculation as the canonical available-cash model and add a separate net-worth view.

**Alternatives considered:** Universal double-entry ledger, clamping negative balances, treating market gains as cash.

**Reason:** The current model is coherent when cash sources, allocations, valuations, and liabilities are classified explicitly. A full accounting-ledger rewrite would add substantial migration and UI complexity without being required for a consumer expense tracker.

## ADR-003 — Investment activity gets transaction provenance

**Decision:** Add an investment transaction ledger and retain holdings/lots as compatibility projections.

**Alternatives considered:** Continue editing aggregate holdings directly; replace every finance table with one universal ledger.

**Reason:** Broker imports, FIFO evidence, fees, taxes, transfers, and splits require transaction history, while the rest of the app does not require a universal ledger.

## ADR-004 — Dashboard generation is declarative and read-only

**Decision:** The LLM may create a validated `DashboardPanelSpec` selected from allowlisted recipes and renderers.

**Alternatives considered:** Generated Python, SQL, Streamlit code, HTML, or arbitrary tools.

**Reason:** Declarative specs make panels persistent, auditable, model-independent, and safe to render from canonical finance queries.

## ADR-005 — Local ML is tiered by hardware

**Decision:** Use a small CPU OCR pipeline as the baseline and benchmark optional document VLMs such as OvisOCR2 as GPU fallbacks.

**Alternatives considered:** OvisOCR2 as the universal default; remote OCR; installing multiple VLMs by default.

**Reason:** Receipts need low latency and modest memory on ordinary desktops. OvisOCR2 is promising for difficult documents but its official high-performance serving path is GPU-oriented. Models must earn inclusion through the app's Serbian/English receipt benchmark.

## ADR-006 — One canonical period contract

**Decision:** Extend `domain/periods.py` with month, quarter, year, and custom `[start, end_exclusive)` selections shared with TypeScript.

**Alternatives considered:** Page-local filters and inclusive internal end dates.

**Reason:** A single contract prevents mixed-period metrics and off-by-one errors while preserving page-specific presentation.

**Compatibility:** Existing `month_bounds`/`monthBounds` callers remain supported. The AI comparison tool retains its existing `end_a`/`end_b` field names, but those values now explicitly mean `end_exclusive`; its prompt, deterministic planner, result labels, and query all use that same meaning.

**Dashboard semantics:** Transaction flows and their comparisons use the selected period. Monthly budgets are summed for full months and prorated by covered calendar days for partial custom months. Present-value concepts (unallocated cash, debt, net worth, upcoming bills, current fun money) stay live/current until valuation history can support truthful historical reconstruction.

## ADR-007 — Opening data is one atomic snapshot

**Decision:** Onboarding previews and commits available cash, savings, terms, loans, and holdings as one idempotent opening snapshot.

**Alternatives considered:** Independent forms that partially save; forcing historical transaction imports.

**Reason:** Reconciliation must be understandable and recoverable. New users should not need to recreate their full financial history.

**Implementation contract:** The snapshot is additive and all entered amounts are canonical EUR. “Unallocated cash” is signed and means cash added by this opening position; existing rows are never rewritten. Loans use today's outstanding balance and remaining term. Savings balances exclude term principal. Holdings create a FIFO opening lot and may include a current valuation. A user-scoped `Income.settlement_ref` marker embeds the normalized payload hash, making same-payload retries no-ops and rejecting key reuse with different data without adding a second balance store.

## ADR-008 — Mobile storage uses first-party Expo SQLCipher

**Decision:** Upgrade Expo and use `expo-sqlite` SQLCipher with keys/tokens in SecureStore and development builds.

**Alternatives considered:** Keep memory storage; retain the earlier `op-sqlite` plan; plain SQLite; rewrite the app.

**Reason:** First-party Expo storage removes an unnecessary native dependency while meeting encrypted offline persistence requirements. Memory storage is a release blocker.

**Key handling:** Generate one 256-bit key with `expo-crypto`, apply it before any database access, and keep it in SecureStore. The database key is not biometric-bound because biometric enrollment changes must not make the ledger unreadable; app-entry biometrics are a separate gate. Pairing tokens are device-bound. Android system backup is disabled until the app has an explicit encrypted export/import flow, preventing restoration of a database without its Keystore key.

## ADR-009 — Broker connectivity is file-first

**Decision:** Start with IBKR Activity CSV and a generic documented CSV format.

**Alternatives considered:** Live broker APIs and credential storage.

**Reason:** File imports deliver portable, local, auditable functionality without introducing credential, uptime, or regulatory dependencies.

## ADR-010 — Tax features provide evidence, not filing logic

**Decision:** Report lots, proceeds, fees, withholding, and realized gains; do not calculate jurisdiction-specific filings.

**Alternatives considered:** Country presets and booking projected unrealized tax as income/basis.

**Reason:** The existing accrual behavior is not a real cash event and produces misleading financial records. Filing rules are jurisdiction-specific and temporally unstable.

## ADR-011 — UI supports calm and detailed postures

**Decision:** Calm is the default; a persisted Detailed view exposes tables and evidence. Coaching/rewards remain contextual.

**Alternatives considered:** One universally dense interface; constant gamification; separate UI frameworks.

**Reason:** Everyday finance entry needs clarity, while portfolio and audit workflows need density. The existing Streamlit primitives can support both without a rewrite.

## ADR-012 — Migrations are additive and compatibility-first

**Decision:** Use expand/migrate/contract changes, protocol negotiation, idempotent backfills, and tested backups.

**Alternatives considered:** Destructive schema replacement and synchronized desktop/mobile flag days.

**Reason:** Existing desktop data, unfinished mobile clients, and a dirty worktree must remain usable throughout the implementation.

## ADR-013 — QR pairing is parsed locally and confirmed explicitly

**Decision:** Scan only the desktop JSON pairing payload, validate its HTTP(S) URL and code locally, populate the form, and require the user to tap Pair before any request is sent.

**Alternatives considered:** Pair immediately after scanning; accept arbitrary QR URLs; remove manual pairing.

**Reason:** A QR code is untrusted input. Local validation plus an explicit confirmation prevents a scan from silently contacting an attacker-controlled endpoint while preserving the manual fallback.

## ADR-014 — One mobile runtime provider above Expo Router

**Decision:** Mount SQLCipher, biometric gating, account state, ledger refresh, and the durable sync outbox once above the Expo Router tab tree.

**Alternatives considered:** Reopen persistence in every route; keep a monolithic screen with local tab state; add a general state-management library.

**Reason:** The written mobile architecture requires Expo Router. A single React context is sufficient to prevent duplicate database opens and outbox loss across routes without adding another state dependency.

## ADR-015 — Cache revisions are account namespaces

**Decision:** Seed every new account's shared `data_revision` with a random nonzero 52-bit value, then increment normally.

**Alternatives considered:** Clearing every Streamlit cache on account deletion; relying on SQLite row IDs never being reused; adding a cache-generation table.

**Reason:** SQLite can reuse a deleted user ID while process-wide cached reads outlive that account. A JavaScript-safe random revision seed prevents `(user_id, revision)` collisions across account lifetimes without coupling the database layer to Streamlit or adding schema.

## ADR-016 — Portfolio imports use one immutable transaction table

**Decision:** Store each buy/sell in `PortfolioTransaction`, keep FIFO allocations as immutable JSON evidence on that row, and retain `Holding`/`HoldingLot` as current projections.

**Alternatives considered:** Separate allocation/provenance tables immediately; keep aggregate-only holdings; replace all finance data with a universal ledger.

**Reason:** One transaction table is sufficient for broker identity, batch provenance, per-trade FX, fees, withholding, closed-position history, and FIFO evidence. A separate allocation table adds joins and migration surface before any demonstrated query needs it.

**Import contract:** Generic and IBKR CSV parsing is read-only. Non-EUR rows require an explicit `1 EUR = X trade currency` rate. A batch with rejected/conflicting rows writes nothing; unsupported IBKR sections are listed and ignored. Accepted rows commit in chronological order in one transaction, and re-imports are idempotent by user, case-folded broker/account/execution identity, or normalized row fingerprint. A reused identity is accepted only when the canonical financial payload matches exactly. Manual-sale fallback identities include holding, date, quantity, and price so distinct same-day fills remain distinct. Historical trades never replace a newer holding quote.

## ADR-017 — Tax data is recorded, not manufactured

**Decision:** Manual/imported sales store explicit withholding evidence. The portfolio UI no longer books a projected unrealized-tax accrual into income or cost basis.

**Alternatives considered:** Country-rate presets that calculate and post tax; a jurisdiction-specific filing engine.

**Reason:** Estimated unrealized tax is neither a realized cash event nor reliable filing logic. Preserving broker evidence keeps reconciliation accurate without pretending to implement changing national tax rules.

## ADR-018 — Local OCR models must pass the receipt corpus

**Decision:** RapidOCR 3.9.2 with PP-OCRv6-small remains the CPU baseline. OvisOCR2 is integrated only as a loopback benchmark target; it is not selectable for production receipts until it passes the field, calibration, and latency gates in `reports/ocr-model-evaluation.md`.

**Alternatives considered:** Make OvisOCR2 the universal default; use Tesseract alone; install every promising document VLM; send difficult receipts to a cloud provider.

**Reason:** PP-OCRv6-small is orders of magnitude smaller than a document VLM and improved total accuracy from 60% to 100% on the app corpus. OvisOCR2 is promising but its official path is GPU-oriented and generative OCR must prove that it does not hallucinate financial fields. Images remain local by default.

**Provider contract:** Every backend returns `OCRDocument` with explicit engine/model identity. Upload limits apply before every backend/fallback, Tesseract uses a killable subprocess timeout, model initialization is singleton-safe, raw receipt cache entries expire, and optional Ovis traffic is restricted to HTTP loopback.

## ADR-019 — LLM dashboard panels are saved validated chart recipes

**Decision:** A user may save a visible Ask-your-data chart as one of three fixed, read-only dashboard recipes. The persisted specification contains only a generated ID, safe title, allowlisted recipe/visualization, dashboard-period mode, and bounded row limit. Panels render from the dashboard's already-filtered canonical expense data, are capped at eight, and may be atomically moved one slot up or down within the owner's saved list.

**Alternatives considered:** Execute model-generated Python/SQL/HTML; add a general dashboard query language; persist chart values; introduce a new database table; expose live/as-of balance recipes before historical valuation semantics exist.

**Reason:** The existing validated chart path and `ui_layout` JSON document already provide the necessary trust boundary and per-user persistence. Saving a chart the user can see is the confirmation step, keeps financial data read-only, and avoids a speculative execution engine or schema. Current-balance, portfolio, forecast, and net-worth panels remain excluded until their period/as-of semantics are explicit.

## ADR-020 — Travel filters flows; trip pacing remains live

**Decision:** Travel reporting uses the same Month/Quarter/Year/Custom half-open periods as the dashboard. The configured annual travel budget is prorated by exact covered days for filtered reporting. Trip cards remain live/current: upcoming trips spend zero until their start, ongoing trips stop at today, and past trips use the complete trip interval.

**Alternatives considered:** Keep current-year-only reporting; compare every filtered period with the full annual budget; let the global period alter trip status; continue grouping only dates with expenses.

**Reason:** Expenses are flows and should obey the selected period, while a trip's envelope/pacing is a current planning object with its own date window. Exact daily proration makes month/quarter/custom budget comparisons honest, and a complete calendar grid prevents zero-spend days from distorting the pace line.

## ADR-021 — Paged sync uses a server-owned frozen keyset session

**Decision:** `/api/v2/sync` accepts a bounded `snapshot_page`, but the page number is only sequence validation. Page zero creates an in-memory, server-owned session containing the trusted prior sync time, a frozen cutoff, and per-table immutable-ID keysets. Continuations are read-only and must arrive in order. The server advances the device cursor to the frozen cutoff only after `truncated=false`; the phone merges every page before applying the snapshot or acknowledging its outbox. A server restart expires the session and returns 409 so the phone can safely restart at page zero.

**Alternatives considered:** Mutable offsets; a client-supplied keyset; removing the 5,000-row cap; persisting snapshot manifests in the database; advancing after page one; trusting a client timestamp; silently accepting a partial snapshot.

**Reason:** Rows inserted or updated during offset paging can shift later pages and be skipped permanently. Freezing timestamped membership and walking immutable IDs prevents that shift; changes after the cutoff arrive on the next sync. Keeping keysets server-owned prevents a hostile client from forging a terminal cursor and thereby advancing the server-issued conflict timestamp. This local single-process app does not need a persistent manifest: restart is a recoverable 409, not data loss.

**Update (2026-12-28, NJO-22):** The phone now stores the cursor itself, after it has stored the snapshot, and sends it back with the next request. A lost last response therefore no longer skips rows. The current rules are in `mobile/sync-transport.md`.

## ADR-022 — Mobile bootstrap is one encrypted cached context

**Decision:** Persist the validated Sync v3 bootstrap document as one versioned encrypted-KV value and expose it through the root provider. Restore it only when a device token also exists; refresh it after pairing and every complete pull/push.

**Alternatives considered:** Keep bootstrap transient; split settings, taxonomy, rates, revision, and server time into separate tables/stores; copy desktop settings into each feature screen's local state.

**Reason:** The server already defines one coherent bootstrap contract. Keeping it intact makes restart behavior atomic enough for read-only context, avoids drift between duplicated fragments, and gives remaining screens a single validated source while local ledger writes remain independent and offline-first.

## ADR-023 — Foreground sync first; scheduled background sync is device-gated

**Decision:** Automatically sync when a paired, unlocked app returns to the foreground, using the same serialized complete-snapshot path as manual sync. Persist the last successful time and keep manual controls. Do not add OS-scheduled background-task dependencies until lifecycle, battery policy, and termination behavior can be tested on a physical Android/iOS device.

**Alternatives considered:** Run overlapping pull/push calls; start an in-process timer; add Expo background-task packages and declare completion from prebuild alone; make sync fully manual.

**Reason:** Mobile operating systems may suspend or kill timers, and background scheduling is native behavior that the current host cannot execute. Foreground activation covers normal daily use with no new dependency, while the shared lock and existing durable outbox preserve correctness. This is an explicit release gate, not a claim that OS background delivery is complete.

**Status (2026-12-29):** The app also syncs once after an app start and after an unlock (NJO-117). Before, it never synced by itself with the biometric lock on, because it is locked at the moment it returns to the foreground.

## ADR-024 — Mobile keeps Expo/React Native and uses five task-oriented tabs

**Decision:** Retain Expo SDK 57 / React Native and organize the companion as Home, Activity, Plan, Wealth, and Insights, the same names as the desktop menu, with sync and security under Settings (until 2026-12-28: Home, Track, Plan, Insights, and Data). The root provider remains the sole owner of encrypted persistence and sync. New screens derive from existing local records and the validated bootstrap rather than adding route-owned databases or state libraries.

**Alternatives considered:** Rewrite in Flutter/native; retain the two-tab walking skeleton; mirror every desktop page one-for-one; add Redux or another global-state package.

**Reason:** The current framework already passes native configuration, Router, SQLCipher, SecureStore, biometric, camera, TypeScript, and Hermes gates. The remaining problem was information architecture, not framework capability. Five task-oriented tabs keep frequent entry close, separate planning/insights from data administration, and reuse the tested root-provider boundary without another dependency.

## ADR-025 — Mobile receives minimum settings and exposes data only after unlock

**Decision:** The bootstrap API returns only an explicit allowlist of non-secret display/planning settings; encrypted provider, mail, backup, and integration credentials never enter the response. On-device provider state may open encrypted persistence during startup, but account, ledger, bootstrap, conflicts, store access, and the sync token are not exposed until biometric/device-passcode unlock succeeds. Backgrounding a biometric-enabled app relocks it and interrupts successful sync acknowledgement.

**Alternatives considered:** Return the complete `UserSettings` row; blacklist known secret suffixes; load data behind a visually locked overlay; derive the SQLCipher key from biometrics; let an in-flight sync mark success after relock.

**Reason:** A blacklist will miss future credentials, and encrypted ciphertext is still a credential artifact that a paired phone does not need. A visual overlay alone leaves sensitive rows live in React state. Keeping the database key independent from biometric enrollment preserves recoverability, while an app-entry state gate minimizes exposure and retaining an interrupted outbox makes the next sync safe.

## ADR-026 — Async sync writes use exact ownership tokens

**Decision:** A mobile outbox push carries the generation of every drained record; acknowledgement removes only that exact generation, while a newer same-record edit remains queued and is overlaid after the incoming snapshot. Server conflict resolution uses a conditional unresolved-row claim and completes the optional validated Device write, audit, revision bump, and resolved flag in the same database transaction.

**Alternatives considered:** Acknowledge by table/id only; block all editing during network requests; resolve conflicts through read/apply/resolve transactions; accept last-writer-wins between two resolution requests.

**Reason:** Table/id identifies a record, not the version the server actually accepted. Blocking the UI is brittle and hostile to offline entry. Likewise, checking a conflict before a separate write leaves a race in which the losing resolution can still mutate financial data. Generation tokens and conditional database claims are the smallest explicit ownership proofs for these asynchronous boundaries.

## ADR-027 — Windows launchers validate a repo-local interpreter

**Decision:** Desktop run/build scripts invoke a validated repository-local `.venv` (or the managed local fallback) directly. When neither interpreter starts, they may recreate `.venv` with `uv`; dependency installation uses `uv pip --python` when available and never silently falls back to an unrelated global Python. The release installer remains versioned independently as 1.1.0, while the Git release point is the user-requested `1.1` tag.

**Alternatives considered:** Activate whichever historical virtual environment directory exists; depend on `python`/`streamlit` from `PATH`; bundle a custom Python bootstrapper; disable Windows Application Control for unsigned local builds.

**Reason:** Windows virtual-environment launchers retain an absolute base-interpreter path and can survive as broken files after Python is removed. Direct validation makes that failure visible and recoverable without adding a bootstrap layer or weakening host security policy. Unsigned artifacts blocked by Application Control must be signed by a trusted publisher or run from the verified source environment; the policy is not bypassed.

## ADR-028 — Mobile snapshot tombstones delete local rows

**Decision:** Pulled `is_deleted=true` rows delete the matching local mobile record instead of entering the normal upsert path. Holdings use the existing zero-position representation (`quantity`, `cost_total`, and `cost_eur` all zero) because the desktop holding model has no tombstone column; mobile create, update, and zero-position delete mutations all enter the durable outbox. A mobile-created holding explicitly starts at one EUR-denominated unit. Later mobile edits send only the symbol, so they cannot overwrite the desktop quantity, original currency, or original-currency cost basis that the compact phone model does not know; the UI directs those edits to desktop. Zero-position payloads retain the symbol required if a pending create is replaced by a delete before its first sync.

**Alternatives considered:** Ignore server tombstones; keep holding mutations local-only; add a second mobile-only deletion protocol; migrate the desktop holding schema immediately.

**Reason:** Upserting a deletion marker recreates data the user deleted, while local-only holding edits silently diverge across devices. Reusing the server's validated holding fields closes both paths without a new protocol or schema migration; pending local mutations still win until their existing conflict flow resolves them.

## ADR-029 — Packaged server modes own their runtime-only defaults

**Decision:** The packaged Streamlit child explicitly disables `global.developmentMode` while retaining the fixed local server port. When `sys.stdout` or `sys.stderr` is absent, the packaged API child replaces Uvicorn's console-dependent default with one bounded rotating log file under the existing local application-data directory; normal console launches keep Uvicorn's standard logging.

**Alternatives considered:** Remove the fixed Streamlit port; edit the user's global Streamlit configuration; patch Streamlit's bundled source path; attach a console to the desktop executable; disable Uvicorn logging for every launch.

**Reason:** PyInstaller moves Streamlit outside a path containing `site-packages`, which makes Streamlit 1.61.1 infer development mode even though the application is a production bundle. A windowed PyInstaller executable also legitimately has no console streams. Setting both runtime-only defaults at the shared launcher boundary fixes every shortcut child without changing user configuration, losing packaged API diagnostics, or weakening source-mode diagnostics.

## ADR-030 — A release claim requires a visible entry point and packaged proof

**Decision:** Keep Streamlit for the current desktop release, but treat a capability as shipped only when it has a discoverable user-facing entry point, an honest empty/error state, focused behavior coverage, and—when it depends on an optional runtime—a diagnostic executed against the packaged application. Dashboard, Ask, OCR, local ML, Travel, and Portfolio improvements must be visible from their primary pages rather than hidden behind unrelated expanders or benchmark scripts.

**Alternatives considered:** Rewrite the desktop in React/Tauri before improving it; count backend services, dormant controls, or benchmark adapters as completed product features; continue describing source-only behavior as installed behavior.

**Reason:** Streamlit already connects the tested Python finance, OCR, ML, and AI services with no translation layer or duplicate desktop domain model. The reported failure was not a demonstrated framework limit: the release retained the old hierarchy and omitted RapidOCR from the bundle. A framework rewrite would delay the repair. If a future design requires offline browser state, fine-grained client routing, complex drag-and-drop composition, or native-window behavior that Streamlit cannot deliver cleanly, revisit the desktop framework with measured requirements.

**Status (2026-12-28):** The React desktop app has replaced Streamlit, see ADR-035. The rule about release claims still applies to it: the packaged app was not tested on Windows yet (NJO-17).

## ADR-031 — OvisOCR2 is an explicit advanced local runner, not the default

**Decision:** Bundle RapidOCR 3.9.2, ONNX Runtime, and PP-OCRv6-small as the default receipt path. Allow an advanced user to select a separately hosted OvisOCR2-compatible server, but restrict it to unauthenticated HTTP loopback URLs, refuse redirects, retain the existing upload limits/timeouts, and show the engine/model actually used. The app does not download or bundle OvisOCR2.

**Alternatives considered:** Keep OvisOCR2 benchmark-only and invisible; bundle the 0.8B model/runtime; accept LAN/cloud endpoints; replace RapidOCR as the default before measurement.

**Reason:** The user explicitly wants a local-ML upgrade path, while ordinary PCs need a small dependable CPU baseline. A visible advanced loopback option makes the existing adapter usable without increasing the base install by a document VLM or allowing receipt images to leave the PC. OvisOCR2 remains benchmark-gated before it can become the default; selection is not an accuracy endorsement.

## ADR-032 — Receipts are not uploaded to cloud OCR

**Decision:** The app has no cloud OCR and no setting that suggests it. Both settings pages lost the "Allow cloud OCR fallback" checkbox, and the desktop API rejects the field. The owner confirmed this on 2026-12-28 for now; uploads may return later as a new feature.

**Alternatives considered:** Keep the checkbox but disable it; store the opt-in now and build the upload later.

**Reason:** The checkbox was never saved and no upload code exists, so it promised something the app cannot do. An upload feature first needs a stored opt-in, a disclosure, a provider and a revocation that takes effect immediately.

## ADR-033 — Phone sync uses HTTPS with a pinned self-signed certificate

**Decision:** The sync API serves HTTPS by default with the certificate that the PC makes once. The pairing QR code carries its SHA-256 fingerprint, and a small native Android module of the phone app accepts only that certificate. `EXPENSE_TRACKER_TLS=0` is the way back to plain HTTP. The owner chose HTTPS on 2026-12-28 (NJO-56).

**Alternatives considered:** Stay on plain HTTP at home; trust the certificate on first use; install a private certificate authority on the phone; a public host name with a CA certificate.

**Reason:** The bearer token and all entries crossed the home network in plain text. The QR code is already a trusted channel from the PC screen to the phone, so pinning needs no extra step from the user and has no first request that could be intercepted. React Native's `fetch` has no pinning, so native code is needed. The module exists only for Android, because the app is built only for Android today.

## ADR-034 — The desktop app is the default, on the same data folder

**Decision:** `run_server.bat`, `launcher.py` and the installed shortcut start the React desktop app. The Streamlit app starts only with `--browser`, until it is removed. The owner decided on 2026-12-28 that the desktop app replaces the browser app and that no fallback is needed, because this is not a live product (NJO-19). From source, the launcher now uses the `data` folder of the checkout, as `run_server.bat` always did.

**Alternatives considered:** Copy `data` to `%LOCALAPPDATA%\ExpenseTracker` on the first start; keep the browser app as the default until the installer is tested (NJO-17).

**Reason:** The old launcher used `%LOCALAPPDATA%\ExpenseTracker` also from source, and copied `data` only into an empty folder. One old log file there was enough to start with an empty database. With one folder there is nothing to copy or merge: entries, key, certificate and paired phones stay as they are. The pages are built from source on start when they are out of date, because old pages against a newer API can fail.

**Status (2026-12-28):** `--browser` and the Streamlit app are removed, see ADR-035.

## ADR-035 — The Streamlit app is removed

**Decision:** The Streamlit pages, their cached readers, and everything that only served them are deleted: `app.py`, `app_pages/`, `onboarding.py`, `queries.py`, `insights.py`, the page parts of `ui/`, `.streamlit/`, and the hosting files (`Dockerfile`, `compose.yaml`, `Caddyfile`, `run_tunnel.bat`). The owner decided on 2026-12-28 that no fallback is needed (NJO-19). `services/`, `domain/`, the models, the sync API and the database stay as they are; no table or stored value changes.

**Alternatives considered:** Keep the old app behind `--browser`; keep only the hosting; make the new pages reachable from other devices.

**Reason:** Every old page has a replacement (parity ledger in `IMPLEMENTATION_STATUS.md`), and two interfaces on one database doubled the work for each change. Three things end with it. Another device can no longer open the app in a browser; a phone uses the phone app. There is no server deployment, because the desktop pages listen only on `127.0.0.1`. The key can no longer come from the Streamlit secret `encryption_key`; `EXPENSE_TRACKER_DB_KEY` with the same text gives the same key, unless the text is itself a 64-digit hex or a 32-byte base64 key.
