# Data Revision and Backups

> The cached readers of the Streamlit app (`queries.py`) were removed on 2026-12-28 (ADR-035). The desktop routes read the database on each request. The revision counter stays.

## 1. The revision

- `users.data_revision` is one integer for each user. It starts at a random 52-bit number, so a deleted and recreated account id cannot repeat an old revision.
- `db.get_data_revision(user_id)` reads it, 0 for an unknown user.
- `db.bump_data_revision(user_id, include_household=True, session=None)` adds one. With `include_household` it does so for every member of the household.
- With `session` the bump is part of the caller's transaction, so the write and its revision are saved together or not at all. This is the form that `services/` uses. Without `session` it uses `UPDATE ... RETURNING` on its own connection.
- The desktop bootstrap route and the sync API (`api.py`) return the revision, so a client can see that data changed.

## 2. Contract for a write

A command in `services/` bumps the revision once, in the transaction of the write, and writes the audit entry in the same session. A command that receives the caller's `session` leaves the bump to that caller. Routes and the MCP server do not bump again.

Two caches remain, both in the process: `services/travel_apis.py` keeps a successful weather or place answer for 30 minutes, and `forecasting.py` keeps fitted category models. None of them is a source of truth.

## 3. Local backups

- **Path:** `backup_db(force=False)` in `db.py:4603` → `BACKUP_DIR = env BACKUP_DIR or <folder of an overridden DB_PATH, else BASE_DIR>/backups` (`tests/conftest.py` overrides to temp dir).
- **SQLite-only, WAL-safe, ciphertext-preserving:** returns `None` when `engine.dialect != "sqlite"` or DB missing; else `src = _raw_connect(DB_PATH)`, `dst = _raw_connect(tmp)`, `src.backup(dst)` (uses raw keyed connections — backup file is already SQLCipher ciphertext).
- **Atomic writes:** copy lands in `<dest>.tmp`, then `os.replace(tmp, dest)`; no stray `.tmp` leftovers (`tests/test_backup.py:test_backup_is_atomic_no_tmp_files`).
- **One-per-day throttle:** marker file `<BACKUP_DIR>/.last_backup` stores `date.today().isoformat()`; non-forced `backup_db()` returns `None` when marker == today. `force=True` always takes a fresh timestamped snapshot (`expense_tracker_YYYY-MM-DD_HHMMSS_<6hex>.db`) and **must capture same-day changes** (regression `test_force_backup_captures_same_day_changes`).
- **Retention:** `BACKUP_RETENTION_DAYS = 30` (defined in `domain/money.py`, imported through `utils`; fallback 30) — prunes backups where `(today - parsed_date).days > retention` by filename date prefix. GitHub path (`github_backup.py`) has separate retention (14 days, capped 1-90) operating on remote GitHub folders.
- **Marker is best-effort:** failure to write `.last_backup` does not turn a successful backup into an exception.

## 4. Gotchas

- `_get_session_factory(expire_on_commit=False)`: do not change it to `True`; `tests/test_db.py:test_expense_roundtrip_after_session_close` would raise `DetachedInstanceError`.
- `PRAGMA busy_timeout=5000` and `journal_mode=WAL` let the page server, the jobs and the sync API share the file. Do not remove them.

Tests: `tests/test_cache_revision.py`, `tests/test_backup.py`.

*Last verified on 2026-12-28, after the removal of the Streamlit app (NJO-19).*
