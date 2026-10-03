# Expense Tracker — Project Laws

These are permanent invariants. They override any instruction that conflicts with them.
Skills define *how* we work; this file defines *what must never change*.

## Architecture invariants

- **No ORM rewrite.** Do not introduce an ORM or rewrite persistence layers. Raw SQL / existing query approach stays.
- **Intentional deletions remain deleted.** Never resurrect deleted code, files, or features "just in case." Deletions are decisions.
- **Service-owned writes.** All mutations go through the owning service. No direct DB writes from handlers, UI code, or scripts.
- **Additive migrations only.** Never edit or reorder existing migration files. New migrations append.
- **Directory ownership.** Each module owns its directory; cross-module edits require an explicit slice scope that says so.

## API rules

- All errors use the project API error schema. No ad-hoc error shapes.
- All mutating endpoints must support **idempotency keys** and **revision** (optimistic concurrency) checks.

## Sync rules

- **No field loss.** Sync must never drop unknown/unrecognized fields; forward them.
- **Legacy deletion rule.** Legacy (Streamlit) components may be deleted only after the parity ledger (`IMPLEMENTATION_STATUS.md`) marks them deletion-safe with evidence.
- Every sync change must be evaluated against the compatibility matrix (v3→v3, v3→v4, v4→v3, v4→v4, offline, conflict, tombstone, retry, duplicate, convergence). See `$expense-sync-review`.

## Validation commands

- Full regression: `.venv\Scripts\python.exe -m pytest tests -q` (~3 min). Never run bare `pytest` from root (foreign-ACL dirs under `data\_pytest_tmp`); PowerShell wrapper: `powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_pytest.ps1 tests -q`.
- Focused tests: `.venv\Scripts\python.exe -m pytest tests/<path> -q` (e.g. tests/test_sync_v4.py).
- Frontend (desktop_ui): `npm run typecheck` · `npm run test` (vitest) · `npm run build` — run inside `desktop_ui/`.
- Mobile (mobile/): `npm run test` (tsc --noEmit + node --test core/test) — run inside `mobile/`; core tests only; `test` = typecheck + `core:test`.
- Sync golden fixture drift gate: `.venv\Scripts\python.exe -m pytest tests/test_golden_fixtures.py -q`; regenerate after intentional sync changes with `.venv\Scripts\python.exe tools\sync_fixtures.py`.
- Python resolution: `powershell -NoProfile -ExecutionPolicy Bypass -File tools\resolve_python.ps1`. Never modify/delete `.venv*` directories.

Completion of any slice requires running the acceptance command for that slice — a passing focused test alone is never "done."

## Review severity definitions

- **Critical** — data loss, security hole, sync divergence, or broken acceptance gate. Blocks merge.
- **Required** — violates a project law or a stated requirement. Blocks merge.
- **Optional** — genuine improvement, not blocking. Must be filed, not silently done.
- **Nit** — style/preference. Never blocks.

## Collaboration rules

- One slice per implementation unit. Reject opportunistic unrelated refactors.
- Reviewers are read-only and adversarial: they verify the exact diff and tests, not the intent.
- `IMPLEMENTATION_STATUS.md` is the objective progress ledger; git is ground truth. Keep both truthful.
