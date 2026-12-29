# STATE.md — Coordinator working state (history)

> **History. The text below this note was not updated since 2026-10-05.** "Current
> step", "Next step", "User action items", "Gate status" and all counts are the
> state of that day. Active tasks are in Linear (project "Expense
> Tracker"). The current state is in
> [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md). What changed since then
> (checked on 2026-12-29):
>
> - `restore/main` is on GitHub since 2026-12-27, so user action (a) is done.
>   Action (b), the search for the cause of the deletion, has no recorded result.
> - Gate 5 (UI parity): done (NJO-13, NJO-14).
> - Gate 8 (ML and AI): done in Wave 8 and NJO-9, NJO-10, NJO-11.
> - Gate 9 (hardening): done (NJO-15).
> - Gate 1 (installer cells): NJO-17 is Done, but the results of the eight cells were
>   not recorded. Backup, restore and upgrade in the installed app are open (NJO-78).
> - Gate 10 (cutover): the desktop app is the default and the Streamlit app is
>   removed (ADR-034, ADR-035). `restore/main` was merged into `main` on 2026-12-29
>   ([PR 74](https://github.com/n-jokic/Expense-Tracker-Consumer-Edition/pull/74)). The final release check is open (NJO-19).

> RECREATED 2026-09-08 after the 2026-09-07 external deletion event destroyed the
> workspace (~22:56–23:04: `.git` — never pushed — source tree, `.venv`; Recycle Bin
> empty; no Defender detections; cause unidentified, admin investigation pending).
> Restored via a 5-agent recovery from GitHub origin @`9b84441` + session-DB
> Read/Write/Edit records + exec-log dumps + final `__pycache__` bytecode + disk
> survivors (tests/, tools/, ui/, utils.py). Coordinator-owned reconstruction.

## Current step

**WAVE BATCH COMPLETE (2026-10-05) — 5G ✅ · Wave 3 gate ✅ (#56) · Wave 6 ✅ ·
Wave 7 ✅ · hardening batch ✅.** Since the 5G wrap (G1 b77ab23 · G6 80fcbc1 ·
G4 5033db5 · G2 ea190e7 · G3 4dae3d2 · G5 731ce58; decisions 9/10 CAS waivers
ledgered #53/#54): Wave 3 formal security gate PASSED (d9fc784, two auditors,
zero Critical/Required); Wave 6 pins + travel fixes (4d65f09, 99c2caf, #57);
backlog batch — P1 money hardening @4742a7a (notes cap #46, future-asof #47,
trashed-settle #48 + gate-found out-of-order asof double-booking closed in the
same commit), P2 UI polish @60c297a (#51/#55), P3 read-path @1e05f3c (#52,
#57 Z-shape), mobile #44 @989b9b9 (tripId v2 migration; sync matrix
offline/convergence improve); W7-T trip mutations @969f238
(services/travel_commands.py + 3 routes + TravelPage UI; desktop-delete ==
sync-tombstone equivalence gate-verified; two opposing-remedy Requireds on
read caps resolved under the read-serves-stored ruling, P3 precedent);
foundation pins @add1031 — **ALL 8 lost test files now regenerated.**
**QA verification swarm (user-directed, 8 scoped agents): ALL CLEAN — zero
refuted claims against any committed slice.** Ledger: dispositions annotated
(#38 @c5e7452 · #44 · #46/#47/#48 @4742a7a · #52 @1e05f3c resolved; #51/#55/
#57 partial), wave record + new Optionals in #58 (travel residual read caps,
migration coverage gap, soft-deleted marker suppression, Wave-3 A/B items…).
Remaining legacy-only surfaces: ask (Gate 8), log_income (5H-class),
custom-milestone mutations + deferred settings writes.
NEXT: Waves 8-10 (ML advisory, hardening, cutover), iscc installer cells
(env-gated: physical Windows + iscc), backlog remainder from #58, push to
origin (user auth pending).
Baseline: pytest 1777/0/3 · typecheck clean · vitest 158 · mobile 52/0 ·
goldens fresh. NOTE: git identity repo-local.**

Prior state (superseded): 5E terms/interest committed @c5e7452 (gates clean:
317ac2a lineage; 285cd17 = AGENTS.md restore); restoration 2026-09-08
verified at 1,525/0/3.

**The 67-test gap vs the pre-incident 1,593:** CLOSED 2026-10-05 — all 8 lost test
files regenerated as new characterization slices: `test_2_foundation_schema`
(@add1031), `test_desktop_dashboard{,_definition,_drafts}` (@4d65f09),
`test_desktop_household` (@ea190e7), `test_desktop_insights` (@80fcbc1),
`test_desktop_travel` (@4d65f09 + mutations @969f238), `test_desktop_wealth`
(@b77ab23). Originals unrecoverable; pins derive from live behavior.

## Next step

**5G contract PINNED (2026-10-04 discovery). Coordinator decisions on the 8 flags:
(1) Wealth = Option A — remove term_accounts from /wealth; WealthPage consumes
client.savingsTerms(); optional HoldingItem.value_eur enrichment allowed. (2) count
== post-cap length, STAYS — document in TermsResponse docstring + pin test. (3)
GET /household EXPOSES invite_code to members (membership-gated; legacy parity) —
deliberate update of the test_desktop_api allowlist pin. (4) HouseholdMutationResponse
= MutationResponse + invite_code. (5) Settings PATCH = currency + rates + display-name
ONLY; password/account/data-export/categories/sync/ML/settings_ai writes DEFERRED
(named risks in ledger). (6) AuditLogPage + RewardsPage as separate nav routes
(parallelism > nav compactness). (7) rates-refresh failure = 200 changed=false
("Couldn't reach the rate service — keeping your last known rates."). (8) NO
household e2e in 5G (no money moves; second-identity harness = stretch).

**Unit order: G1 ✅ · G6 ✅ · G4 ✅ (audit_log home) → **G2 NOW (Household
mutations, full 4-gate team)** → G3 (Settings) → G5 (Rewards read).
ask = Gate 8 territory; log_income = dedicated 5H-class slice (auto-allocation ×
5D engine interplay). Shared-file discipline: client.ts / App.tsx /
tests/test_desktop_api.py / server/desktop/app.py hunks land one unit at a time.
Lost-file map: wealth→G1, household→G2, insights→G6; travel/dashboard*/foundation
→ waves 7/6/hardening. Full contract detail in the 5G discovery record (session
DB) — implementer briefs below carry everything needed per unit.**

**Slice 5E (terms/interest) — DISCOVERY COMPLETE (2026-09-08); pinned contract below.
Premise corrections: portfolio.py has NO term views (legacy surface = app_pages/savings.py
only; read-only term list already lives in wealth.py + WealthPage); the "2-month
settlement lag" memory is UNSOURCED — settlement is immediate; the only lag is the
interest-posting default asof = end of previous month. Treat code+suite as truth.**

**Coordinator decisions on the discovery's flags:** (a) open under unknown goal →
404 GOAL_NOT_FOUND (mirrors 5D rename/archive; INSUFFICIENT_FUNDS only for a KNOWN
goal with insufficient principal); (b) 5E open payload has NO early_annual_rate —
legacy leaves it NULL; early withdrawal is principal-only unless a rate was agreed
out-of-band (document in UI); (c) term EDIT is deferred off the wire entirely (legacy
raw-edit can change the locked amount without the goal debit = zero-sum break; file
safe-edit design as backlog); (d) ALL FIVE mutating 5E delegates bump AFTER commit (open :905/:911, settle
:974/:980, post_interest :1069/:1075, archive :1208/:1214, restore :1484+) — since
5E-0b this is an ENGINE INVARIANT, not a wrapper obligation: all six 5E wrappers
take the DEFAULT release_on_error=True; the `_PostCommitGuard` write-carrying
commit handshake (before_flush marks → after_commit latches if marked →
after_rollback demotes)
automatically keeps the claim on any post-commit failure (retry = 409
IDEMPOTENCY_UNKNOWN_OUTCOME, never double-write). Do NOT copy rename's
release_on_error=False (would turn benign pre-commit 422s into 409s). The
in-execute-release pattern is needed ONLY for deterministic rejections that surface
AFTER a commit inside execute (rename's taken-path shape; none of the five 5E
delegates has it — open_term's InsufficientFunds raises in-session pre-commit →
unlatched → default release → same-key retry re-executes and sees the pinned 422).
5E-1 test pins: per-wrapper same-key-retry-after-deterministic-rejection → same 422;
per-wrapper post-commit bump-failure → 409 UNKNOWN (precedent
test_rename_bump_failure_replays_unknown_outcome_never_404).

**Pinned 5E contract (implementer brief; full detail in the discovery record):**
Service wrappers NEW in services/savings_commands.py mirroring 5D conventions
(scopes `plan.savings_term_open/_settle/_archive`, `savings_term_restore`,
`plan.savings_interest_post`; claim-first engine; hash excludes FX-derived EUR;
MAX_DEPOSIT_EUR cap after conversion; consistent native triples): `open_term`
(→ commands.open_term_from_goal; add optional `deposited` param, default None =
legacy byte-identical, new path passes −q2(native) — REQUIRED-B sync fix #1),
`settle_term` (payout via calculate_term_payout, kind matured/early/no_dates mirroring
savings.py:269-294; → settle_term_account with realized_interest_eur; its principal
credit gets the same optional `deposited` fix — REQUIRED-B sync fix #2),
`archive_term` (→ soft_delete_account_checked, exact guard message),
`restore_term` (→ restore_savings_account_checked, exact guard messages),
`post_interest` (→ post_monthly_interest, asof default end-of-prev-month; naturally
idempotent via accrual_key), `list_terms` (read-only; get_savings_accounts +
accrued_value/maturity_value + get_locked_savings parity finance_queries.py:471-484).
Wire (server/desktop/plan.py, 5D conventions, ids-only in paths, CSRF + optional
Idempotency-Key, `_SAVINGS_MUTATION_ERROR_RESPONSES`): GET `/plan/savings/terms`
(?limit 1..100; TermsResponse{terms[TermItem], locked_eur, count}); POST
`/plan/savings/terms` {goal_name,name,amount,currency,annual_rate_pct,start_date,
maturity_date,notes} → "Term deposit opened." (404 GOAL_NOT_FOUND per decision (a);
422 MUTATION_REJECTED/UNSUPPORTED_CURRENCY/INSUFFICIENT_FUNDS exact messages);
POST `.../terms/{id}/settle` {} → "Term deposit settled." / changed=false no-op
parity; POST `.../terms/{id}/archive` {} → "Term deposit archived." / 422 exact
guard; POST `.../terms/{id}/restore` {} → "Term deposit restored." / guards exact;
POST `/plan/savings/interest/post` {asof?} → "Interest posted." / "No interest due."
(changed=false branching precedented). UI: client.ts methods + pinned types;
PlanPage "Term deposits" section (KPI Locked (term), open form rate default 3.0
maturity default +1y, table w/ Settle+Archive, busy scopes term-*). Tests: NEW
tests/test_desktop_plan_terms.py (transport validation; zero-sum open; non-EUR
consistent triple pin; INSUFFICIENT_FUNDS exact + nothing-written; inverted dates/
rate/name exact 422s; settle matured/early/no-early-rate payout math per
test_term_payout.py:48-91; settle replay no double credit; archive/restore guards;
interest-post €3.10 acceptance + rerun no-op + two-user goal-name isolation over
HTTP; GET goals stays posted-only == 0.10 pin) + PlanPage/client vitest + e2e
extend savings.e2e.ts or terms.e2e.ts (create 600 → open CD-12 400 @3% → zero-sum
asserts → settle → balance 400 closed → interest post → posted-only total).
5G = Wealth page (+ regenerate lost test_desktop_wealth.py there), Household,
Settings, ask/audit_log/rewards/log_income homes.

1. **5E-0 (#34 extraction) IN FLIGHT** — when it lands: full gates (verifier +
   code-reviewer + architecture + security) before commit, then dispatch 5E-1
   against this contract.
2. **Mobile restoration IN FLIGHT** — closes the `cd mobile && npm run test`
   validation gap + sync_fixtures --check.
3. After 5E: 5F/5G per parity ledger; Wave 3 formal gate once the tree stabilizes;
   backlog batch #30–#36 + the new term-edit-deferral item.

## User action items (standing)

(a) `git push origin restore/main` — blocked on credentials (gh auth login or
GitHub Desktop); nothing is safe until pushed. (b) Admin-level deleter
investigation (vssadmin shadows, Defender quarantine, USN journal).

## Gate status

| Gate | Status |
|---|---|
| 0 — reality audit recorded | passed pre-incident; ledger reconstructed post-incident |
| 1 — executable Windows baseline | code done pre-incident; 8 physical installer cells pending (needs iscc + real Windows) |
| 2 — contracts frozen | error contract frozen pre-incident; #22 remainder open |
| 3 — security kernel | **PASSED 2026-10-04** — formal 2-auditor gate clean (route matrix 36/36 CSRF+auth; 62 cross-user authz probes; secrets canaries zero-leak; envelope incl. old api.py finding resolved; idempotency + injection clean); Optionals #56 |
| 4 — vertical slice proven | passed pre-incident (Playwright against real backend) |
| 5 — UI parity | 5A–5D accepted (5D rework gate-verified post-restoration); 5E–5G open |
| 6 — dashboard engine | engine accepted pre-incident (D1); lost pins regenerated @4d65f09 (CRUD/definition/drafts 44 tests) + travel defects fixed @99c2caf; remaining findings filed #57 (created_at Z-shape, dashboard undo design, persisted drafts = feature) |
| 7 — travel + sync v4 | **travel mutations ✅ @969f238 (4-gate team; sync matrix ALL-PASS — desktop delete == sync tombstone; mobile #44 loop closed); sync v4 verified functionally complete** (full matrix pinned, goldens fresh); wave closed 2026-10-05 |
| 8 — ML advisory | open |
| 9 — hardening | open |
| 10 — cutover | open |

## Log

| Date | Entry |
|---|---|
| 2026-09-07 | **INCIDENT.** External deletion (~22:56–23:04) destroyed workspace + `.git` (never pushed) + `~/.zcode` agent dirs. All survivors + session DB + rollouts + artifacts salvaged to `Temp\zcode_5d_salvage_full` (136 MB). No clean backup existed (no Proton sync root, single drive, empty Recycle Bin). |
| 2026-09-08 | **RESTORATION.** 5 agents (backend, UI, root-modules, integration+finishing, verification) rebuilt the tree from origin @`9b84441` + session-DB tool records + exec logs + final bytecode + disk survivors. Root modules bytecode-exact (11/13 value-equal, launcher/make_cert byte-exact). 5D rework (R1 affected_ids cap, R2 target carry, R3 in-txn bumps + rename no-release) restored and verified green for the first time. Focused 54/0; integrated suite driven 1,313/159 → **1,525/0/3**; UI 101 vitest + 5 playwright. Commits `03d7206` (checkpoint), `5b2e3b8` (finishing). Gates: verifier PASS (55 probes), code-reviewer clean. Disclosed rebuilds (single-source, unverifiable): `services/undo.py` tail, `UNDO_COMMANDS` trio, `ml/registry.py`, README v1.2.1 sections, desktop_ui Travel/Wealth/Settings pages + index.html; one test arithmetic fix (340.10) forced by the recovered final edit. 8 unrecoverable test files documented above. The workspace dir was overlay-restored in place (rename blocked by locked cache dirs); inert locked junk remains at `.pytest_cache_local`, `.tmp/pytest-cache`, `data/_pytest_tmp`; recovery sources remain in `Temp\zcode_5d_salvage_full` + `Temp\zcode_5d_rebuild`. Push to origin PENDING user auth. |
| 2026-10-04 | **5E terms/interest + 5G G1/G6/#50/G4.** 5E committed and gate-clean (285cd17, a2a111c, 6e6fe3b, 317ac2a + ledger 822d233-lineage; #43 resolved by 5E-0b post-commit guard). G1 Wealth Option A (b77ab23), G6 insights pins (80fcbc1), #50 period-overflow fix (ff293a1), ledger (822d233). G4 audit-log home (5033db5): first dispatch died on the 5-hour usage limit with a near-complete tree; Explore audit found only App.tsx wiring missing; finishing implementer closed it + repaired 7 never-green page tests. Verifier PASS (full 5-cmd re-run + live probes), code-reviewer clean → Optionals #52. Baseline now **1621/0/3 · typecheck · vitest 126**. |
