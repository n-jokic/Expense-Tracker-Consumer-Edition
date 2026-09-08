# Expense Tracker 2.0 — Revised plan: custom agent roster + per-step commits

## What changed from the previous plan
1. **Agent roster replaced.** The five new custom subagents (`~/.zcode/agents/`) now fill the swarm roles; `general-purpose` is no longer used for slices:
   - **Implementer** (GLM-5.3-Flash, writable) — one bounded slice, follows AGENTS.md law.
   - **test-verifier** (read-only) — independently tries to falsify each completion claim; returns PASS/FAIL + evidence + uncovered behavior + missing tests.
   - **code-reviewer** (read-only) — exact-diff review; verdict per Critical/Required/Optional/Nit; must state "No Critical or Required findings." to pass.
   - **architecture-reviewer** (read-only) — engaged when a slice touches layer boundaries, service-owned writes, schema, or sync/desktop separation.
   - **security-auditor** (read-only) — engaged for every security-relevant slice (sessions, CSRF, mutations, dashboards, sync); owns the Wave 3 gate style.
   - **Explore** (read-only) — investigation/audits.
   Extended per-slice protocol: Discover → Specify → RED → **Implementer** implements → Focused test → Broader test → **test-verifier** (falsify claim) → **code-reviewer** (diff) → **architecture-reviewer**/**security-auditor** when applicable → Critical/Required? rework : **commit**.
2. **Commit after every successful step** (user mandate). Each green gate ends with a targeted `git add <slice files>` + conventional commit. No sweeping commits of the pre-existing ~100-file dirty tree; those files enter history only via their own accepted slices.

## Step 0 — Plan docs (immediately on approval)
- Update PLAN.md §1.1/§1.2 to the roster + gates above and the commit-per-step policy; note it in STATE.md. **Commit 1** (`docs: adopt swarm agent roster and per-slice commit protocol`).

## Wave 0 completion (docs/ledger only)
- **Slice 0.3:** Implementer populates `IMPLEMENTATION_STATUS.md` from the four completed audits (capability ledger w/ file:line evidence: persistence/migrations, services, desktop API + sessions + activity mutation pipeline, dashboard ×4 modules, sync v4 + golden corpus, ML registry/artifacts, launcher, mobile core, packaging; parity snapshot: 19 Streamlit pages vs 9 React routes, all deletion-safe=no; verification baseline 1397/2/2 with both failures classified; slice queue seeded with N1/N2/B/D1/D2/C/D/E + audit findings). test-verifier checks claims vs ground truth; code-reviewer reviews. **Commit 2**.
- **Slice 0.4:** Implementer replaces AGENTS.md validation-command placeholders with the confirmed commands (`.venv\Scripts\python.exe -m pytest tests -q` full ~3 min — never bare pytest; `cd desktop_ui && npm run typecheck && npm run test`; `cd mobile && npm run test`; golden gates via tests/test_golden_fixtures.py / tools/sync_fixtures.py). Verify + review. **Commit 3**.

## First implementation slices (each: Implementer → test-verifier → code-reviewer → commit)
- **S1 — Regenerate sync golden fixtures** (`python tools/sync_fixtures.py`) to match in-tree sync v4 work. Acceptance: golden fixture tests + full suite green except S2's known failure. architecture-reviewer pass (sync surface).
- **S2 — Bisect + fix order-dependent failure** `test_concurrent_same_expense_key_writes_once` (test isolation vs latent write-once defect). Acceptance: full suite green twice consecutively. security-auditor pass (mutation semantics).
- **S3 (= N1) — Launcher startup serialization:** `_prepare_state` under mutex; concurrent launch waits for complete healthy metadata; continuous sync-child checks; race coverage in launcher.py + focused startup tests.
- **S4 (= N2, after S3) — Nonsecret readiness:** unauthenticated health readiness; UI sole startup-secret exchange. security-auditor pass mandatory.
- **S5–S7 (= B/D1/D2) — Accept-or-rework reviews of the in-tree fixes** (they appear done but unreviewed): B = App.tsx canonical UUID/metric payload + non-live fetch guard; D1 = dashboard_data merged filters/overrides/period/comparison or structured unsupported errors, no nine-dataset reduction (architecture-reviewer mandatory); D2 = sync_core UUID rejection. Each accepted area = one commit.
- **E (parallel, read-only) — Money-safety review** of the completed Parfit work: security-auditor + code-reviewer, coordinator decision, ledger row.
- **Then C (reproducible native build)** — includes pywebview-in-venv fix + spec find_spec guard — **and D (installer WebView2 + install/upgrade/uninstall data preservation)**.

## Required-findings backlog (ledger rows, scheduled to later waves)
dashboard_api.py direct DB writes (service-owned-writes law; Wave 6.5); api.py sync raw HTTPException vs error envelope (Wave 2.5); no Playwright anywhere (Gate 4 blocker, Wave 4); no WebView2 bootstrapper in installer.iss (Wave 1.4/10.5); protocol-negotiation scheme vs plan §7.3 (evaluate in Wave 7); undo.py utcnow deprecation (Wave 9).

## Standing rules (unchanged)
All AGENTS.md project laws; reviewer verdicts block on Critical/Required; acceptance command required per slice, focused-green alone is never done; STATE.md/IMPLEMENTATION_STATUS.md updated per slice; only reviewed slices are committed.

> POST-INCIDENT NOTE (2026-09-08): the program's git history (S1…5D) was lost in the
> 2026-09-07 deletion (never pushed) and is preserved as restoration commits on
> `restore/main`. Wave 5 is complete through 5D; resume at 5E. Push before proceeding.
