# STATE.md — Coordinator working state

> RECREATED 2026-09-08 after the 2026-09-07 external deletion event destroyed the
> workspace (~22:56–23:04: `.git` — never pushed — source tree, `.venv`; Recycle Bin
> empty; no Defender detections; cause unidentified, admin investigation pending).
> Restored via a 5-agent recovery from GitHub origin @`9b84441` + session-DB
> Read/Write/Edit records + exec-log dumps + final `__pycache__` bytecode + disk
> survivors (tests/, tools/, ui/, utils.py). Coordinator-owned reconstruction.

## Current step

**RESTORATION COMPLETE AND GATE-VERIFIED (2026-09-08).** Tree at the canonical
workspace path, HEAD `5b2e3b8` on `restore/main`. New baseline:
**pytest 1,525 passed / 0 failed / 3 skipped** (3rd skip env-gated: no PyInstaller
build); desktop_ui typecheck clean + **101 vitest** + **5/5 playwright** specs.
Restoration gates: test-verifier **PASS** (all claims reproduced + 55 money-safety
probes green, incl. the three never-executed 5D rework fixes R1/R2/R3 — no
double-moves under bump-failure monkeypatching) and code-reviewer **"No Critical or
Required findings"** (independent bytecode re-verification 1.000 across root modules).

**The 67-test gap vs the pre-incident 1,593:** 8 test files existed only in the two
lost unpushed scaffold commits and in NO recoverable source — `test_2_foundation_schema`,
`test_desktop_dashboard{,_definition,_drafts}`, `test_desktop_household`, `test_desktop_insights`,
`test_desktop_travel`, `test_desktop_wealth`. Not fabricated; regeneration = new slices
when their surfaces come up (5E–5G will exercise several).

## Next step

1. **User action items:** (a) push `restore/main` to origin — two attempts hung on an
   interactive credential prompt; run `git push origin restore/main` after `gh auth login`
   or via GitHub Desktop. NOTHING is safe until pushed. (b) Admin investigation of the
   deleter (vssadmin shadows, Defender quarantine, USN journal) — it also swept `~/.zcode`.
2. **Resume the program:** slices 5E–5G (terms/interest; recurring/loans/big-purchases;
   Wealth, Household, Settings + ask/audit_log/rewards/log_income homes) per the
   parity ledger in IMPLEMENTATION_STATUS.md; then Wave 3 formal gate, Wave 6,
   Waves 7–10, 8 physical iscc cells.
3. Backlog batch (see ledger #30+): restoration-flagged Optionals + the verifier's
   missing-test pins (archive-seam, resurrect-parity, racing same-key, FX rate-change
   replay, cross-scope key namespace).
4. 5D savings slice is COMPLETE incl. rework verification; its reviewer Optionals
   (pre-5E `run_idempotent` extraction — EXTENDS to the undo path too; posted-accrual
   interest pin; 1M-vs-10M target-cap + posted-only interest_total ledger notes;
   read-helper placement; legacy inconsistent-triple compat note; rename crash-window
   docstring) are filed, not done.

## Gate status

| Gate | Status |
|---|---|
| 0 — reality audit recorded | passed pre-incident; ledger reconstructed post-incident |
| 1 — executable Windows baseline | code done pre-incident; 8 physical installer cells pending (needs iscc + real Windows) |
| 2 — contracts frozen | error contract frozen pre-incident; #22 remainder open |
| 3 — security kernel | open |
| 4 — vertical slice proven | passed pre-incident (Playwright against real backend) |
| 5 — UI parity | 5A–5D accepted (5D rework gate-verified post-restoration); 5E–5G open |
| 6 — dashboard engine | open |
| 7 — travel + sync v4 | sync v4 code bytecode-exact post-restoration; wave open |
| 8 — ML advisory | open |
| 9 — hardening | open |
| 10 — cutover | open |

## Log

| Date | Entry |
|---|---|
| 2026-09-07 | **INCIDENT.** External deletion (~22:56–23:04) destroyed workspace + `.git` (never pushed) + `~/.zcode` agent dirs. All survivors + session DB + rollouts + artifacts salvaged to `Temp\zcode_5d_salvage_full` (136 MB). No clean backup existed (no Proton sync root, single drive, empty Recycle Bin). |
| 2026-09-08 | **RESTORATION.** 5 agents (backend, UI, root-modules, integration+finishing, verification) rebuilt the tree from origin @`9b84441` + session-DB tool records + exec logs + final bytecode + disk survivors. Root modules bytecode-exact (11/13 value-equal, launcher/make_cert byte-exact). 5D rework (R1 affected_ids cap, R2 target carry, R3 in-txn bumps + rename no-release) restored and verified green for the first time. Focused 54/0; integrated suite driven 1,313/159 → **1,525/0/3**; UI 101 vitest + 5 playwright. Commits `03d7206` (checkpoint), `5b2e3b8` (finishing). Gates: verifier PASS (55 probes), code-reviewer clean. Disclosed rebuilds (single-source, unverifiable): `services/undo.py` tail, `UNDO_COMMANDS` trio, `ml/registry.py`, README v1.2.1 sections, desktop_ui Travel/Wealth/Settings pages + index.html; one test arithmetic fix (340.10) forced by the recovered final edit. 8 unrecoverable test files documented above. The workspace dir was overlay-restored in place (rename blocked by locked cache dirs); inert locked junk remains at `.pytest_cache_local`, `.tmp/pytest-cache`, `data/_pytest_tmp`; recovery sources remain in `Temp\zcode_5d_salvage_full` + `Temp\zcode_5d_rebuild`. Push to origin PENDING user auth. |
