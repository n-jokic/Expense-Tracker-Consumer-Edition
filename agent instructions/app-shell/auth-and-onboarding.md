# Auth and Onboarding — Login, Throttling, Registration Toggle & 2-Step Wizard

## 1. Purpose
Per-user authentication and first-run setup that hydrates Streamlit session state before the shell renders navigation. Owns bcrypt password lifecycle, shared-bucket login throttling, registration toggle (env vs secrets precedence), and the 2-step onboarding wizard gated by onboarding_complete (default False — never skip accidentally). Together with shell-and-navigation.md it explains how unauthenticated users never reach app_pages/*.py.

**Desktop app:** `POST /api/web/v1/session/login` in `server/desktop/app.py` uses the same `login_user`, so both apps have the same password rules and the same throttling. A sign-in then lives in a server-side session with a cookie and a CSRF token (`server/desktop/sessions.py`). New accounts: `desktop_ui/src/app/CreateAccountPage.tsx`, with the same `_registration_enabled` switch. First setup: `server/desktop/setup.py`, `services/setup_commands.py` and `SetupPage.tsx`; it is offered, not enforced, so the other pages work before it is finished. Password change, account deletion and categories: `server/desktop/account.py`, `services/account_commands.py`.

## 2. Source Scope
| File | Lines | Symbols |
|------|-------|----------|
| auth.py | 299 | hash_password 26, verify_password 30, _attempts/MAX_ATTEMPTS/WINDOW_SECONDS 41-43, _client_key 58, _throttled 70, _registration_enabled 81, _valid_email 100, _valid_password 104, _valid_registration, register_user 127, login_user 151, check_password, change_password 195, logout, render_login_page 227, require_auth 293 |
| onboarding.py | 227 | render_onboarding: step 0 hero, step 1 currency and budget, step 2 opening position |
| db.py | 5166 | User model, get_user_by_username, username_exists, email_exists, create_user, set_onboarding_complete, update_user_password, get_settings, save_settings, _SETTINGS_DEFAULTS |
| services/commands.py | - | preview_opening_snapshot, create_opening_snapshot |
| queries.py | 285 | save_settings (refresh settings + bump_db_version), get_settings, bump_db_version, db_version |
| domain/money.py | - | SUPPORTED_CURRENCIES, get_rates, get_currency_symbol (imported through utils) |
| app.py | 229 | auth gate 44, onboarding gate 65, hydration 48-59, rate form race |

No onboarding classes; wizard is three branch render_onboarding step 0/1/2 dispatched via session_state.onboarding_step.

## 3. Internal Architecture
```
       login flow                          register flow
render_login_page                          _registration_enabled
  header, columns [1,2,1]                    -> env ALLOW_REGISTRATION
  tabs: Login / Create Account               -> st.secrets fallback
      |                     |                -> default true (open LAN)
      v                     v
  login_form            register_form (password == confirm)
  username lower+strip  username lower+strip, email lower+strip
  password strip        password strip
       |                     |
       v                     v
  _throttled            _valid_registration
  key=local|username      (3 chars, letters/digits/_, email form,
  MAX_ATTEMPTS 5           password: 8 chars, <=72 bytes, digit)
  WINDOW 60s            username_exists/email_exists
       |                hash_password (bcrypt.gensalt)
       v                create_user (DB unique constraint is source of truth)
  get_user_by_username       |  race -> "just taken"
   miss -> verify against    v
   a dummy hash         -> success message ("Please log in")
  verify_password
  pop throttle on success
       |
       v
  st.session_state: authenticated, user_id, username, display_name, household_id, onboarding_complete, onboarding_step=0
  st.rerun() -> app.py gate falls through

onboarding.py render_onboarding
  step = session_state.onboarding_step (default 0)
  step 0: welcome hero + 3 border cards -> "Let's get started" -> step=1 rerun
  step 1: currency select and rate field outside the form (the rate field appears at once when DC != EUR)
          form with the monthly budget in EUR
          Save -> validate rate >0 with NaN guard; re-read currency_rates; q.save_settings({default_currency, monthly_budget, currency_rates}) -> step=2 rerun
  step 2: form onboard_opening_snapshot, amounts in EUR
          as-of date, unallocated cash, savings goals, term deposits, loans, holdings
          Preview -> preview_opening_snapshot -> reconciliation numbers
          Confirm & finish -> create_opening_snapshot (one transaction, idempotency key, sets onboarding_complete) -> rerun
          "Start with no opening balances" -> create_opening_snapshot with empty lists -> rerun

app.py gate: if not st.session_state.get("onboarding_complete", False): render_onboarding(); st.stop()
             default False so fresh install never leaks into dashboard
```

## 4. Important Symbols
| Symbol | File:Line | Role |
|--------|-----------|------|
| hash_password | auth.py:26 | bcrypt.hashpw + gensalt, utf-8 roundtrip |
| verify_password | auth.py:30 | bcrypt.checkpw; warns on exception, returns False; never echos raw error to UI |
| _attempts / MAX_ATTEMPTS / WINDOW_SECONDS | auth.py:41-43 | defaultdict(deque) / 5 / 60 — in-memory shared bucket |
| _client_key | auth.py:58 | returns "local" — X-Forwarded-For explicitly NOT trusted |
| _throttled | auth.py:70 | sliding window: popleft older than 60s; len>=5 -> True else append now and False |
| _registration_enabled | auth.py:81 | env var first, then st.secrets, default True; checks 1/true/yes/on |
| _valid_email | auth.py:100 | regex ^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$ |
| _valid_password | auth.py:104 | 8 chars min, 72 bytes max (bcrypt limit), requires digit |
| register_user | auth.py:127 | lowercases username/email, strip password, validates, checks existence, bcrypt hash, create_user; unique constraint race handled |
| login_user | auth.py:151 | lower+strip, throttled check, get_user_by_username, dummy-hash check for an unknown user, verify_password, pop throttle on success |
| check_password | auth.py | password check of a signed-in user; wrong attempts count with those of the sign-in |
| change_password | auth.py:195 | check_password, _valid_password, update_user_password |
| logout | auth.py | pops 13 keys (authenticated,user_id,username,display_name,household_id,onboarding_complete,onboarding_step,settings,db_version,dc,rates,pair_code,weekly_summary_sent), cache_data.clear, clear_categorizers |
| render_login_page | auth.py:227 | HTML header, columns, tabs conditional on _registration_enabled, login_form, register_form |
| require_auth | auth.py:293 | init_db; if authenticated return True else render_login_page and return False |
| preview_opening_snapshot / create_opening_snapshot | services/commands.py | validate and total the opening position / write it once and complete onboarding |
| set_onboarding_complete | db.py:4435 | flips User.onboarding_complete True + audit UPDATE |
| get_settings | db.py:3901 | returns dict(_SETTINGS_DEFAULTS) if no UserSettings row |
| save_settings | queries.py:280 | _db_save_settings + session refresh + bump_db_version |
| SUPPORTED_CURRENCIES | domain/money.py:14 | 12 codes for step 1 select |
| get_rates | domain/money.py:52 | DEFAULT_RATES merged with stored currency_rates |
| get_currency_symbol | domain/money.py:38 | SUPPORTED_CURRENCIES.get fallback |

## 5. Inputs / Outputs
**Inputs:** Form fields (username/email/password/display_name, DC/budget/rate, opening position), env/secrets ALLOW_REGISTRATION, EXPENSE_TRACKER_TLS, st.session_state, DB User/UserSettings rows, in-memory _attempts deque.

**Outputs:** DB rows (User, UserSettings, and the opening Income, Savings, SavingsAccount, Loan, Holding rows), session_state mutations, reruns, success messages, audit_log entries, error messages (generic "Incorrect username or password" for both missing user and bad password to avoid enumeration).

**Contract with shell:** require_auth seeds session before any app.py hydration; render_onboarding mutates onboarding_step / onboarding_complete and persists via q.save_settings / create_opening_snapshot; app.py gate st.stop() ensures nav never renders mid-wizard.

## 6. State & Ownership
| Key | Written by | Read by | Lifecycle |
|-----|------------|---------|-----------|
| authenticated | render_login_page | require_auth, app.py | True until logout |
| user_id | render_login_page | every DB query, queries.db_version | FK scope |
| username | render_login_page | - | lowercased |
| display_name | render_login_page | sidebar, onboarding step 0 | |
| household_id | render_login_page | household checks | may be None |
| onboarding_complete | render_login_page (from DB), onboarding step 2 | app.py gate | False until wizard finishes or skipped |
| onboarding_step | render_login_page (0), onboarding | render_onboarding | reset on login; 0/1/2 |
| opening_preview / opening_payload | onboarding step 2 | onboarding step 2 | removed after the confirmation |
| settings | queries.save_settings | entire app | dict copy of _SETTINGS_DEFAULTS + DB |
| db_version | app.py | queries.db_version | mirrors data_revision |
| dc / rates | app.py | display formatting | |
| pair_code / weekly_summary_sent | sync/notifications | - | cleared in logout |
| _attempts deque | _throttled | login_user, check_password | process-local, not persisted; shared "local" bucket |

User table onboarding_complete Boolean default False. UserSettings defaults: default_currency EUR, monthly_budget 0. Onboarding step 1 writes monthly_budget as EUR float, even when DC != EUR.

## 7. Execution Flows

### Flow A — First registration then login
1. require_auth sees no authenticated -> render_login_page shows 2 tabs (registration enabled).
2. User fills register_form: display/username/email/pass/confirm; submit checks pass==confirm.
3. register_user: lower+strip, _valid_registration (3-char username, letters, digits and underscore, email, password), username_exists/email_exists, hash_password, create_user. Concurrent race caught by DB unique constraint returns "just taken". Success message "Please log in." — account not auto-logged in.
4. User switches to Login tab, submits login_form; login_user: lower+strip, _throttled with key local|username (all LAN clients share bucket), get_user_by_username, verify_password. On ok: set 7 keys (authenticated, user_id, username, display_name, household_id, onboarding_complete, onboarding_step 0) + rerun.
5. App hydrates, then onboarding gate sees onboarding_complete False -> render_onboarding step 0.

### Flow B — Returning login with throttling
1. Throttle warm: _attempts["local|alice"] has 4 recent entries. 5th bad login -> _throttled sees len 4 -> append, so this attempt proceeds and fails normally.
2. 6th attempt within 60s -> _throttled sees len 5 -> returns True immediately -> "Too many attempts. Please wait a minute..."; deque left untouched (no append). Window slides: entries older than 60s are popped.
3. Successful login pops the throttle entry — lockout resets on correct password. Note: X-Forwarded-For is not read; the shared bucket is an honest tradeoff for a home-LAN app.
4. If onboarding_complete already True (returning user), the gate falls through to sidebar/nav.

### Flow C — Wizard: preferences, opening position and skip guard
1. Step 0 hero: welcome display_name, 3 border cards (Track expenses/Set budgets/Get insights), button -> onboarding_step=1 rerun.
2. Step 1: reads fresh get_settings + get_rates; currency select from SUPPORTED_CURRENCIES outside the form. If DC != EUR, number_input for rate (value get_rates[DC], min 0.0001). Budget EUR step 100 in the form. Submit validates the NaN guard (rate>0 and ==self), re-reads currency_rates, then calls q.save_settings, which bumps db_version and refreshes st.session_state.settings. Then onboarding_step=2 rerun.
3. Step 2: the user enters the opening position in EUR and previews it. preview_opening_snapshot validates the rows and returns the totals; a CommandError is shown as text. "Confirm & finish" calls create_opening_snapshot, which adds all records in one transaction under the idempotency key onboarding-opening-v1 and completes the onboarding. "Start with no opening balances" does the same with empty lists. Guard: the gate defaults to False, so a direct URL or refresh cannot skip the wizard by a missing key. Onboarding does not collect salary_day (UserSettings.salary_day, default 1); it is set on the income page.

## 8. Dependencies
- bcrypt for hash/verify; SQLAlchemy User model with unique username/email constraints as correctness backstop for throttling race.
- Streamlit: st.session_state, st.form, st.selectbox, st.number_input, st.columns, st.container, st.secrets, st.cache_data, st.rerun, st.stop.
- db.py get_user_by_username for login; create_user inside register_user; username_exists/email_exists pre-checks (non-authoritative).
- utils.get_rates used in step 1 to seed rate input from stored rates.
- queries.save_settings for step 1 persistence (bump required for DB cache invalidation); services.commands.create_opening_snapshot for step 2.

## 9. Cross-Subsystem Interfaces
| Consumer | Auth/Onboarding provides | Link |
|----------|-------------------------|------|
| Shell | require_auth gate, onboarding gate, session keys (user_id/display_name/settings/onboarding_*) | -> shell-and-navigation.md |
| Sidebar | display_name header, DC persistence via q.save_settings, rate race re-read | shell sidebar |
| Rate refresh | settings hydration before refresh_rates_if_due; onboarding step1 rate seeding | rates.py:93 |
| Opening position | create_opening_snapshot (savings, terms, loans, holdings, cash) | services/commands.py |
| Settings | _SETTINGS_DEFAULTS keys monthly_budget/default_currency/currency_rates | db.py:3901/3945, onboarding step 1 |
| Navigation | onboarding_complete=False -> st.stop() before pg.run() | shell navigation |

## 10. Architectural Invariants
1. onboarding_complete defaults False (User default, gate get with False) — wizard cannot be skipped by absent key.
2. Password policy enforced both in register_user and change_password: 8 chars, 72 bytes (bcrypt limit), digit required.
3. Username canonicalized lower+strip; email lower+strip — login normalization must match registration.
4. Generic login error "Incorrect username or password" for both missing user and bad password — no enumeration leak.
5. Throttling shared bucket "local": X-Forwarded-For not trusted; MAX_ATTEMPTS 5 WINDOW 60 per username suffix so different usernames do not collide except intentionally shared LAN lockout.
6. Registration toggle precedence: os.environ ALLOW_REGISTRATION wins over st.secrets; missing both -> True; values checked case-insensitive "1/true/yes/on". compose.yaml sets false for public hosting.
7. Wizard step progression only forward via session_state.onboarding_step; no back button — re-rendering step reads persisted settings so state is durable.
8. Opening position amounts are EUR (no rate conversion) — display conversion via get_rates later.
9. set_onboarding_complete writes DB and audit log; queries.save_settings in step 1 also audits; both mutate shared revision.
10. logout pops exactly the 13 keys of its list, with pair_code/weekly_summary_sent, and clears both st.cache_data and ML cache_resource (clear_categorizers) — previous user's model must not leak.

## 11. Change Impact
| Change | Surfaces | Risk |
|--------|----------|------|
| Password policy tweak | auth.py:104 + error strings | Medium — must stay in sync with bcrypt 72-byte limit |
| Throttle window/count | auth.py:42-43, _throttled | High — shared LAN lockout; test concurrent users |
| Registration toggle semantics | auth.py:81, compose.yaml env | Medium — public hosting accidentally open |
| Onboarding step fields | onboarding.py steps 1 and 2 | Medium — _SETTINGS_DEFAULTS keys must exist |
| Add onboarding step 3 | onboarding.py branches | Low — extend step integers, keep gate default |
| Move wizard before hydration | app.py 48-67 | High — onboarding step1 reads get_settings |

## 12. Agent Modification Rules
- Never change default of onboarding_complete gate to True or remove fallback False — would silently skip setup for new accounts.
- Keep throttling key as local|username; do not add X-Forwarded-For, forwarded headers, or cookies — spoofing bypass is real for single-machine app.
- Keep _registration_enabled precedence env then secrets then True; compose.yaml override to false is security boundary.
- Keep password 72-byte check (encoded length) — bcrypt truncates above 72 bytes silently.
- Preserve username lower+strip in both register and login paths — mismatch breaks login after mixed-case signup.
- Keep generic login error for both branches — do not reveal whether username exists.
- Wizard must set both DB flag (set_onboarding_complete) and session flag; setting only one leaves inconsistent state across reruns.
- Setup must save the opening position through create_opening_snapshot (desktop: services/setup_commands.py). It writes all rows, the audit entries and the onboarding flag in one transaction and bumps the revision; do not write these rows from the page.
- Rate validation and sidebar must keep NaN guard (==self) alongside >0 — "NaN > 0" is False so bare >0 check alone would still error but differently; keep both for explicitness.

## 13. Common Tasks Router
| Task | Entry point | Notes |
|------|-------------|-------|
| Change password rules | auth.py:104 _valid_password | Update message strings together |
| Disable public registration | auth.py:81 + compose.yaml | Set ALLOW_REGISTRATION=false env; verify st.secrets not overriding |
| Customize welcome hero | onboarding.py step 0 | 3 border cards + container horizontal_alignment center |
| Add salary_day to wizard | onboarding.py step 1 | Add number_input 1-31 clamped with calendar.monthrange like domain/periods.compute_salary_cycle; persist via q.save_settings |
| Add currency to wizard | domain/money.py:14 SUPPORTED_CURRENCIES | The sidebar reads the same dict |
| Change throttle lockout | auth.py:42-43 | Keep shared bucket comment in sync |
| Modify the opening position | onboarding.py step 2, services/commands.py create_opening_snapshot | Desktop: SetupPage.tsx, services/setup_commands.py |

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
