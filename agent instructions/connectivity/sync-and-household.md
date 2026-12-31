# Sync & Household — Connectivity Reference

> **History:** the Streamlit app and its hosting files were removed on 2026-12-28 (NJO-19). The reasons are in ADR-035 in `DECISIONS.md`. This file describes only the current app.

> **Scope:** Device sync protocol (`api.py` + `sync_core.py`), persistence (`Device`, `SyncConflict`, `Household`), household UI (`desktop_ui/src/app/HouseholdPage.tsx`), Settings → Sync. Covers pairing, push/pull, conflict lifecycle, and shared-household caching.

> **Checked 2026-12-28** against `restore/main` at 617f525. The start, pairing, conflict, household and health parts were checked again on 2026-12-29 at d010db3. The rules for the cursor, unknown fields and conflicts are in `mobile/sync-transport.md`, which wins where this file differs.

---

## 1. Purpose & Scope

Device sync lets an offline phone app record expenses/income without the PC and later reconcile. Households let 2+ users share a combined budget view (not shared ownership — each row stays owned by one `user_id`). This doc is the contract for:

- Pairing a phone to a user (one-time code → bearer token).
- Pushing client changes and pulling server snapshots (server-issued cursor).
- Detecting, storing, and manually resolving conflicts in Settings → Sync.
- Household create/join/leave, invite-code sharing, and combined reads.

Out of scope: receipt OCR, LLM, payment processing. Sync is labelled **EXPERIMENTAL** in `api.py` and README — expect envelope changes.

## 2. Components & Files

| Component | File | Lines | Role |
|---|---|---|---|
| Sync API | `api.py` | 518 | FastAPI app, `/health`, `/api/pair`, `/api/v2/sync`, `/api/v2/bootstrap`, `/api/v2/ask`, `/api/v2/ask/apply`, `/api/v2/conflicts`, `/api/v2/conflicts/{id}/resolve`, body limit, snapshot paging, rate limit, `_auth`, `_bump_after_sync` |
| Sync core | `sync_core.py` | 1230 | Validation, coercion, conflict check, atomic apply, snapshot |
| DB models & helpers | `db.py` | 5166 | `Device`, `SyncConflict`, `Household`, `User`, `UserMilestone`, `create_pairing_device`, `complete_pairing`, `device_by_token`, `touch_device_sync`, `get_devices`, `revoke_device`, `add_sync_conflict`, `get_sync_conflicts`, `resolve_sync_conflict`, `apply_record_fields`, `atomic_update_setting_json`, `bump_data_revision`, household CRUD, audit |
| Desktop household | `server/desktop/household.py`, `services/household_commands.py`, `HouseholdPage.tsx` | — | Create/join/leave, invite code and new code, members list with removal by the owner, sharing settings, combined spending by category and by member. Audited commands under `/api/web/v1/household` |
| Desktop sync settings | `server/desktop/sync_admin.py`, `services/sync_admin_commands.py`, `SyncSection.tsx` | — | Pairing code and QR code, paired phones and revoke, conflicts (keep the phone or the PC version). Routes under `/api/web/v1/sync` |
| Data helpers | `db.py`, `domain/taxonomy.py` | — | `get_household_members`, `get_household_expenses`, `bump_data_revision`, `known_taxonomy`; `remap_category_subcategory` |

## 3. Data Model & State

```python
class Device(Base):  # devices
    id               PK str (uuid4)
    user_id          FK users.id
    name             str default "Phone"
    pairing_code     str | None   # shown once, cleared after complete_pairing
    token_hash       str | None   # sha256(token) — raw token never stored
    token_expires_at datetime | None
    created_at       datetime (utcnow)
    last_sync_at     datetime | None  # cursor — updated by touch_device_sync when the last snapshot page is sent
    issued_cursors   str | None       # last 200 cursors given to this phone; only these and an entry's own updated_at count as `base`

class SyncConflict(Base):  # sync_conflicts
    id           PK int autoincrement
    user_id      FK users.id
    table_name   str   # one of SYNC_MODELS keys
    record_id    str
    device_value JSON  # json_safe(clean) — what device wanted
    server_value JSON  # json_safe(_serialize(server_row)) — what server held
    created_at   datetime
    resolved     bool default False

class Household(Base):  # households
    id          PK int autoincrement
    name        str
    invite_code str unique (e.g. AB12CD34) — regenerated via regenerate_invite_code
    owner_id    FK users.id | None  # the creator; manages members and sharing
    share_prefs JSON | None  # per area (expenses, budgets, income, loans): hidden | visible | editable
    membership_revision int  # changes with each join, leave and removal
    created_at  datetime
    members     relationship User

class User(Base) (relevant fields):
    household_id FK households.id | None
    data_revision int, random start value   # cache-bust counter — bumped on writes

class SyncExtraFields(Base):  # sync_extra_fields
    # unknown fields of a synced record, kept and sent back unchanged

class UserMilestone — not sync-scoped, but household gamification reads it via get_earned_milestone_ids.
```

**Syncable tables (`SYNC_MODELS`):** `expenses`, `income`, `savings`, `savings_accounts`, `loans`, `holdings`, `recurring`, `trips`, `dashboards` — each row PK is a global uuid string.

**Derived state:** `user_settings.sent_markers` is NOT used by sync; sync uses `Device.last_sync_at` as its cursor.

## 4. Flows (End-to-End)

### 4.1 Pairing

```
Desktop app (Settings → Sync)                Phone app                    API (/api/pair)
  | POST /api/web/v1/sync/pairing-codes                                     |
  | create_pairing_device(user_id) → (dev_id, code), valid for 10 minutes   |
  | QR code of pairing_payload(code):                                       |
  | {url, code, cert}                       user scans the QR code          |
  |                                            POST /api/pair {code, device_name}
  |                                                        ──────────────────>|
  |                                           _pair_rate_limited(ip)? 429    |
  |                                           complete_pairing(code, name, over_https)
  |                                           → token (random), token_hash stored, pairing_code cleared, token_expires_at set
  |                                           device_by_token(token) → {user_id, id}
  |                                         <── token + user_id              |
  |                                         phone stores the bearer token    |
```

`url` is the LAN address of the PC with the sync port. `cert` is the fingerprint of the PC certificate, and is absent with `EXPENSE_TRACKER_TLS=0`. Over HTTPS the phone needs `cert`, so the user must scan the QR code: a typed address and code are not enough.

Single-use code; second use of same code → 400. Code expiry enforced by comparing naive vs aware datetimes regression-tested in `tests/test_sync.py::test_pairing_flow_roundtrip`.

### 4.2 Sync push + pull (current)

```
Phone                          API /api/v2/sync (Bearer token)              sync_core
  | POST {since?, changes[]}  // since is capped by the server cursor        |
  | Authorization: Bearer <token>                                             |
  |──> _auth(header) → device_by_token → dev {id, user_id, last_sync_at}     |
  |    init_db()                                                              |
  |    since = client cursor if this PC issued it, else everything           |
  |    result = apply_changes(user_id, changes, dev.last_sync_at) ──────>    |
  |            // a change can carry an earlier `base` cursor                 |
  |            for ch in changes[:MAX_CHANGES]:                               |
  |              split_unknown_fields, validate_fields → clean/errors         |
  |              if errors → failed                                           |
  |              else _apply_update(user_id, table, id, clean, since)        |
  |                   // ONE session: query scoped to user_id+id             |
  |                   // if server_updated > since AND fields_differ → conflict (add_sync_conflict, not applied)
  |                   // else setattr + log_audit → updated:true             |
  |              if not found → create_record (uuid remap if the id belongs to another user)
  |    _bump_after_sync(user_id, result) → bump_data_revision(include_household=True) if applied|conflicts
  |    on the last page: store the cursor for the device and return it       |
  |    snapshot(user_id, since) → the 9 tables of SYNC_MODELS, rows changed after since minus SNAPSHOT_OVERLAP (10 s), and the row of each new conflict; loans, holdings and dashboards always in full; SNAPSHOT_LIMIT per table and page
  |<── {applied:[{id,table,status,(new_id)}], conflicts:[{id,table}], failed:[{id,table,error}], snapshot, truncated, snapshot_page, cursor}
  | Phone merges snapshot, records new_ids for remapped creates               |
```

### 4.3 Sync v1 (removed)

`POST /api/sync` no longer exists. The path `/api/v2/sync` carries protocol version 4; another `schema_version` gets `426`. A request without `schema_version` is accepted.

### 4.4 Conflict resolution (Settings → Sync)

1. `get_sync_conflicts(user_id, resolved=False)` lists unresolved rows.
2. Settings → Sync shows, for each field that differs, the phone value and the current PC value.
3. *Keep the phone version* writes `device_value` to the record. *Keep the PC version* leaves the record as it is.
4. The desktop route is `POST /api/web/v1/sync/conflicts/{id}/resolve`. It needs the `revision` of the conflict as `If-Match`, because the record can change after the list was read.
5. The phone (`POST /api/v2/conflicts/{id}/resolve`) and the desktop app resolve a conflict with `resolve_sync_conflict_atomic`, which writes the value and the resolved mark in one transaction.
6. Exports include `sync_conflicts` sheet (filtered to unresolved).

### 4.5 Household lifecycle

```
All writes go through services/household_commands.py; the functions below are in db.py.
Create: create_household(user_id, name) → (hh_id, invite_code); sets user.household_id.
Join:   join_household(user_id, code) → lookup households.invite_code; sets user.household_id; bumps every member in the same transaction.
Leave:  leave_household(user_id) → household_id = None; bumps the leaver and the remaining members in the same transaction. If the owner leaves, the member with the lowest id becomes the owner. An empty household is deleted.
Remove: kick_household_member(actor, member) — owner only; revision of every member and of the removed person is bumped.
Share:  save_share_prefs(hh_id, actor, prefs) — owner only; expenses always stay shared.
Regenerate code: regenerate_invite_code(user_id) → new unique code, old invalidated.
Reads:  household_view(user_id) → members, spending by category and by member. Built from get_household_members and get_household_expenses, so only the CURRENT members count.
```

## 5. API / Interface Contract

| Endpoint | Method | Auth | Body | Success | Errors |
|---|---|---|---|---|---|
| `/health` | GET | none | — | `{"status":"ok","protocol_version":4}` | — |
| `/api/pair` | POST | none (IP rate limited) | `PairRequest{code: str max 20, device_name="Phone" max 80}` | `{"token","user_id"}` | 400 invalid/expired code, 413, 422, 429 rate limited |
| `/api/v2/sync` | POST | Bearer | `SyncRequest`: `schema_version`, `since?`, `snapshot_page`, `changes` (max 500) | `{applied, conflicts, failed, snapshot, truncated, snapshot_page, cursor}` | 400 changes on a continuation page, 401, 409 expired page session, 413 body over 10 MB, 422 more than `MAX_CHANGES`, 426 other protocol version |
| `/api/v2/bootstrap` | GET | Bearer | — | settings subset, rates, taxonomy, household id, revision | 401 |
| `/api/v2/ask` | POST | Bearer | `{question}` max 2000 | deterministic answer, a proposal, or `requires_local_model: true` | 401, 422 |
| `/api/v2/ask/apply` | POST | Bearer, optional `Idempotency-Key` and `If-Match` | a confirmed budget proposal | `{applied, requires_confirmation, …}` | 400, 401, 409, 422, 429 |
| `/api/v2/conflicts` | GET | Bearer | `resolved` query | `{conflicts, count}`, at most 100 | 401 |
| `/api/v2/conflicts/{conflict_id}/resolve` | POST | Bearer | `{choice: device|server}` | result | 401, 404, 409, 422 |

Errors use the shared shape `{"error": {"code", "message", "details"}}` (`domain/errors.py`). The exact contract is `protocol/openapi.json`; run `python tools/export_openapi.py` after a change in `api.py`.

`Change{ table: str, id: str, fields: dict, base?: str }` — `fields` is validated per-table.

**Headers:** `Authorization: Bearer <raw token>` — token hashed (sha256) in DB; `device_by_token` hashes presented token and checks `token_expires_at`.

**Snapshots:** include the tables of `SYNC_MODELS` as arrays of serialized rows (dates as ISO strings), plus `truncated: bool` when any table hit `SNAPSHOT_LIMIT`. Then the phone asks for `snapshot_page` 1, 2, …; the cursor comes with the last page.

## 6. Validation & Caps

| Cap / Rule | Value | Where | Effect |
|---|---|---|---|
| Pair rate limit | 5 attempts / 10 min per IP | `api.py: _PAIR_WINDOW_S=600, _PAIR_MAX_ATTEMPTS=5, _pair_attempts dict + lock` | 429 with "try again in 10 minutes"; dict cleared when >1000 IPs |
| Pair code length | max 20 | `PairRequest.code: Field(max_length=20)` | Rejects oversized codes |
| Max changes per call | 500 | `sync_core.MAX_CHANGES=500` + `SyncRequest.changes max_length` | 422 if >500; slicing `[:MAX_CHANGES]` as defence in depth |
| Snapshot limit | 5000 rows / table | `SNAPSHOT_LIMIT=5000` | `snapshot(limit=...)` caps per-table; truncated flag true if hit |
| Request body | 10 MB | `api.py: MAX_BODY_BYTES` | 413 `BODY_TOO_LARGE` |
| String length | 500 | `STR_MAX=500` | `validate_fields` rejects `len>500` for str fields (dashboard name: 120) |
| Unknown fields | 8 KB and 10 levels per record | `MAX_EXTRA_BYTES`, `MAX_EXTRA_DEPTH` | → failed |
| Dates | years 1900 to 2200 | `validate_fields` | → failed |
| Protected fields | `id, user_id, created_at, updated_at, revision` | `PROTECTED` tuple | Rejected with "is server-managed" |
| REQUIRED_FIELDS | `expenses`, `income`, `savings`: date; `savings_accounts`: goal_name; `loans`, `trips`: name; `holdings`: symbol; `dashboards`: name, definition_json | `REQUIRED_FIELDS` | Creates without required field → failed, never IntegrityError |
| Pair code validity | ~10 minutes | `complete_pairing` checks the age of the row (`created_at`) | Expired → 400 |
| Token validity | 90 days, renewed at each complete sync (`TOKEN_LIFETIME_DAYS`) | `Device.token_expires_at` | Expired → 401 (`tests/test_api.py::test_expired_token_rejected`) |

**Field schemas (`FIELD_SCHEMAS`):** each table maps field → `date`, `datetime`, `str`, `int`, `float`, `bool` or a structured type (`participants`, `checklist`, `dashboard_definition`); unknown fields are kept in `sync_extra_fields` and returned unchanged, names of protected or existing columns are REJECTED (see `mobile/sync-transport.md`). Type coercion: `date` via `date.fromisoformat(str(v)[:10])`, `str` via `str(v)`, `float` via `float(v)` + `math.isfinite` check, `bool` via explicit `("1","true","yes","on")`/`("0","false","no","off")`/`0/1` — `bool("false")==True` is NOT used. `status` enum: `active|closed` for savings_accounts, `active|paid_off` for loans. Category/subcategory validated against `db.known_taxonomy` (built-in names, `Uncategorized` and the user's own) AFTER legacy remap. Business guards: `amount/budgeted/actual/principal` `>0 && <=MAX_AMOUNT` (744h cap for hours), `target_eur <=MAX_SAVINGS_TARGET`, `balance_eur` is rejected (derived by the server), `interest_rate/annual_rate 0..100`, `loan_surcharge_eur >=0 && <=MAX_AMOUNT`, `currency ∈ SUPPORTED_CURRENCIES`, `loan_payment_type ∈ regular|early`. Derived `*_eur` fields are server-recomputed via `to_eur(amount,currency,get_rates(get_settings(uid)))` — client `amount_eur/budgeted_eur/actual_eur/deposited_eur/amount_eur` is overwritten on create/update (validate_fields with rates + _apply_update/create_record recompute). Expenses whitelist now includes `loan_payment_type, loan_surcharge_eur` (INTEGRATION-C-001).

**Legacy remap:** `remap_category_subcategory` rewrites old taxonomy names before validation (e.g. `"Food & Dining"→"Groceries"`, `"Entertainment"→...`), validated in `tests/test_sync.py`.

## 7. Trust Boundaries & Threat Model

| Boundary | Untrusted → Trusted | Threat | Mitigation |
|---|---|---|---|
| Internet → `/api/pair` | Anonymous IP can try codes | Brute-force enumeration of 6-char codes | Per-IP 5/10min limit, in-memory (+ capped at 1000 IPs). Short codes still brute-forceable locally — codes are random, not sequential. |
| Internet → `/api/v2/sync` | Bearer token holder | Stolen token, forged `since` to skip conflict detection | Token hashed at rest; server-issued cursor (`dev.last_sync_at`) — a client `since` that this PC did not issue gives a complete snapshot and does not count for the conflict check. `parse_since` naive-UTC normalisation avoids tz oracle. |
| Sync changes → DB rows | Arbitrary JSON fields | Mass assignment, column injection, cross-account read/update | Whitelist (`FIELD_SCHEMAS`) + `RESERVED_FIELDS` reject; unknown fields are stored apart from the columns, with size and depth caps; record lookup scoped to `(id, user_id)`; missing foreign row → `create_record` with id-remap (see below). |
| Cross-account id probing | Attacker guesses another user's uuid | Existence oracle via error vs remap | `create_record` checks `existing = query(id==rid).first()`; if exists AND `user_id != caller` → fresh uuid, returns `new_id` to caller, never reveals existence nor crashes. Update path scopes to `user_id` — B cannot edit A's row (`tests/test_sync.py::test_cross_user_ids_*`). |
| String bombs / NaN | Huge strings, `NaN/Inf` floats | DB bloat, JSON breakage | `STR_MAX 500`, `math.isfinite` reject. |
| Snapshot exfiltration | Authenticated user pulls all data | Bounded but sensitive | `SNAPSHOT_LIMIT 5000` + auth scoping per user_id; port 8502 is for the local network or Tailscale, never open to the internet; the desktop API listens only on `127.0.0.1` (see §11). |
| Household invite codes | Anyone with code can join | Code leak → unwanted join | Codes unique (DB index), regeneratable; joining does not expose household expenses beyond combined view. Exports strip `invite_code`. |

## 8. Authentication, Authorization & Secrets

- **Pairing secret:** random code, stored plaintext in `devices.pairing_code` until consumed (cleared on success). Not hashed — short-lived (10 min). Rotation via regeneration is for household codes, not pairing codes (pairing code is one-time).
- **Device token:** random bearer, SHA-256 hashed in `token_hash`; raw token only in API response and on phone. `device_by_token` hashes the input and looks the hash up in the database; also checks `token_expires_at`.
- **Device revocation:** `revoke_device(user_id, device_id)` deletes row — immediate 401 on next call; in the desktop app under Settings → Sync, with a confirm step.
- **Authorization scope:** every DB helper takes `user_id` first; queries always include `user_id` filter. The household creator is the owner: only the owner removes members and changes the sharing settings. Any member can view combined expenses.
- **No credential export:** `export_tables` in `services/data_commands.py` strips `invite_code`; device tokens never appear in exports.

## 9. Concurrency, Atomicity & Ordering

- **Compare-and-update atomicity:** `_apply_update` does `query` → `_norm_dt(updated_at) > since` → `fields_differ` → `setattr + log_audit` inside a single `with get_session() as s:` (commit/rollback scope). SQLite WAL + `busy_timeout=5000` serialises the writes.
- **Audit:** every applied create/update emits `log_audit(s, user_id, "CREATE"/"UPDATE", table, id, {...fields, via:"sync"})` inside the same transaction (via field in details → provenance).
- **Idempotency:** sending the same change again updates the existing row with equal values, so there is no duplicate. A rejected create is reported in `failed`.
- **Ordering:** `snapshot_page` orders the rows by id and continues after the last one (keyset paging); server clock is authoritative.
- **Conflict recording:** `add_sync_conflict` called inside failed-update branch; `device_value` and `server_value` are `json_safe`-converted (dates → ISO strings) — regression-tested for date fields (`tests/test_sync.py::test_conflict_with_date_field_is_json_safe`).
- **Cache invalidation:** `_bump_after_sync` → `bump_data_revision(user_id, include_household=True)` increments `users.data_revision` for user + all household members (if household_id set). Household join and leave bump the members in the same transaction as the change (see §4.5).

## 10. Error Handling, Observability & Audit

| Case | Behaviour | Observability |
|---|---|---|
| Unknown table / missing id | → `failed: {error: "unknown table or missing id"}` | No exception, loop continues |
| Validation error | → `failed: {error: "; ".join(errors)}` — includes field name + reason | Client surfaces per-field |
| IntegrityError on create (NOT NULL missed) | caught → entry in `failed` ("create rejected") | Call does not crash whole batch |
| Conflict detected | → `conflicts` + `SyncConflict` row | UI + exports + `get_sync_conflicts` |
| Oversized payload (>500) | FastAPI 422 (pydantic) | Client must chunk |
| Invalid token / missing Bearer | 401 `UNAUTHORIZED` | No logging of token value |
| Pairing 429 | Raises HTTPException 429 | In-memory counter, not persisted |
| DB busy (WAL) | SQLite busy_timeout retries 5s | Falls back to 500 on persistent failure |

Audit log (`audit_log` table) records every sync CREATE/UPDATE with `via:sync` for later forensics. Exports include last 10k audit rows.

## 11. Configuration & Deployment Surfaces

- **Start:** `run_server.bat` or `run_server.ps1` from source (they build the pages when needed), or the installed app. Both run `launcher.py`, which starts the two servers below and opens the window. There is no server deployment and no container (ADR-035).

| Server | Address | Started by |
|---|---|---|
| Desktop API and pages (`server/desktop/app.py`) | `http://127.0.0.1:<random port>`, only this PC | a thread of `launcher.py` |
| Phone sync API (`api.py`) | `https://0.0.0.0:8502`, reachable on the local network | a child process, `launcher.py --api` |

- **Sync port:** `EXPENSE_TRACKER_API_PORT` (older name: `EXPENSE_TRACKER_SYNC_PORT`), default 8502. The app does not start if the port is in use, so stop a separate `python api.py` first.
- **TLS:** HTTPS is the default, with `<data>/certs/cert.pem` and `key.pem` that `make_cert.py` creates once. `EXPENSE_TRACKER_TLS=0` serves plain HTTP. The rules are in `mobile/sync-transport.md`.
- **Only the sync API:** `python api.py` uses the same port, TLS and data folder settings. It has no pages, so a new pairing code needs the desktop app.
- **Data folder:** `EXPENSE_TRACKER_DATA_DIR`, or `data` in the checkout, or `%LOCALAPPDATA%\ExpenseTracker` for the installed app (`app_paths.state_dir`).
- **DB path:** `DB_PATH = env(DB_PATH) or state_dir()/expense_tracker.db`; tests override before import. `DATABASE_URL` → Postgres via SQLAlchemy (SQLCipher off). SQLite WAL + FK + busy_timeout + encryption key pragma on every connection (`_keyed_pragmas`).
- **EXPERIMENTAL flag:** documented in `api.py` header and the caption of Settings → Sync. Treat sync envelope as unstable; version via `/api/v2/sync` path.
- **Health:** both servers answer `GET /health` without sign-in. The launcher waits for both before it opens the window.
  - Sync API: `curl -k https://127.0.0.1:8502/health` returns `{"status":"ok","protocol_version":4}`. `-k` is needed because the certificate is self-signed; use `http://` with `EXPENSE_TRACKER_TLS=0`.
  - Desktop API: `curl http://127.0.0.1:<port>/health` returns `{"status":"ok"}`. The port is `ports.desktop` in `<data>/launcher-instance.json` while the app runs.

## 12. Tests & Verification

| Suite | Command | What it proves |
|---|---|---|
| `tests/test_sync.py` | `pytest tests/test_sync.py -v` | `parse_since`, `coerce_fields`, `fields_differ`, create/update/conflict/failed paths, legacy remap, cross-account isolation, conflict JSON safety, pairing roundtrip, validation rejects, id remap, snapshot truncation |
| `tests/test_sync_v3.py`, `test_sync_v4.py`, `test_sync_cursor.py`, `test_sync_unknown_fields.py`, `test_sync_loans_holdings.py`, `test_sync_resurrection.py`, `test_schema_negotiation.py`, `test_conflicts_api.py` | `pytest tests/test_sync_cursor.py -v` etc. | further tables, version check, cursor and lost responses, unknown fields, deleted rows, conflicts on the phone |
| `tests/test_api.py` | `pytest tests/test_api.py -v` | health, pair success/single-use/junk, rate limit 429, 401 on missing/bogus/expired token, create+snapshot, cursor handling, payload cap 422, protected field names rejected |
| Desktop sync settings | `pytest tests/test_desktop_sync_admin.py tests/test_pair_payload.py -v` | pairing code, QR payload, revoke, conflicts on the PC |
| Household | `pytest tests/test_household_admin.py tests/test_desktop_household.py -v` | household create/join/leave/regenerate, owner actions, desktop routes |
| Manual (Bash) | `python api.py`, then in a second terminal `curl -k -X POST https://127.0.0.1:8502/api/v2/sync -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d '{"schema_version": 4, "changes": []}'` | Live token + snapshot truncated flag; without a valid token 401 |

Run full gate: `pytest tests/test_sync.py tests/test_api.py -q --tb=short`.

## 13. Pitfalls, TODOs & Guidance for Agents

**Do:**

- Validate every new syncable column by adding it to `FIELD_SCHEMAS` with correct type + STR_MAX + enum checks — otherwise the value never reaches the column. A column that exists on the model but not in the schema is rejected; a name that the server does not know is only stored in `sync_extra_fields` and forwarded.
- Remap legacy category names in `validate_fields` before enum check, and extend `TAXONOMY_MIGRATION` + `_migrate_taxonomy` together.
- Scope every sync query to `user_id`; use `create_record` remap pattern for id collisions.
- Call `bump_data_revision(include_household=True)` after any mutation that household reads depend on.
- Use `json_safe` on any JSON field going into `SyncConflict` — dates crash JSON without ISO conversion.

**Don't:**

- Don't trust `req.since` beyond the cursor that the server issued (`dev.last_sync_at`).
- Don't drop unknown fields, and never write them to a column — `split_unknown_fields` separates them before validation.
- Don't store raw bearer tokens in exports, logs, or session state.
- Don't call `bump_data_revision(include_household=True)` for a member who already left — it no longer reaches the other members. `leave_household` bumps them itself.
- Don't assume pairing codes are hashed — they are transient plaintext but short-lived.
- Don't increase `MAX_CHANGES`/`SNAPSHOT_LIMIT` without measuring SQLite WAL contention on low-RAM hosts.

**TODO / Known gaps:**

- Pair rate limiter is in-memory — restarts reset counters; no distributed limit behind multiple replicas.
- Invite codes are random but short — consider entropy audit if households become public.
- Sync is not end-to-end encrypted — with `EXPENSE_TRACKER_TLS=0` bearer tokens leak over plaintext HTTP.
- `SyncConflict` has no expiry — long-lived unresolved conflicts accumulate; add prune or auto-resolve later.
- Soft deletes (`is_deleted`) are synced as normal field updates — ensure the phone app respects tombstone semantics.