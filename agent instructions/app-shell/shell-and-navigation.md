# Shell and Navigation — App Boot, Shared Sidebar & st.navigation Router

## 1. Purpose
Single-process Streamlit shell that owns boot order, global CSS, per-user session hydration, shared sidebar widgets, and grouped st.navigation routing. Every rerun enters app.py top-to-bottom; no app_pages/*.py renders without passing require_auth and the onboarding gate. This file describes the Streamlit browser app; the desktop app has its own shell (see below). Bundles LAN phone-access UI (get_lan_urls / qr_png / TLS_ENABLED) with deploy surface (.streamlit/config.toml, Dockerfile, compose.yaml).

**Desktop app:** the React shell is `desktop_ui/src/app/App.tsx`. Its `navItems` list gives the pages in order: Home `/`, Activity `/activity`, Income `/income`, Import `/import`, Plan `/plan`, Travel `/travel`, Wealth `/wealth`, Insights `/insights`, Ask `/ask`, Rewards `/rewards`, Dashboards `/dashboards`, Household `/household`, Settings `/settings`, Audit log `/audit-log`. The server side is `server/desktop/app.py`, which serves the built page and the routes under `/api/web/v1`. `launcher.py --desktop` starts it. The jobs that `app.py` runs on each rerun (backup, alert emails, milestones) run hourly there through `services/daily_jobs.py`.

## 2. Source Scope
| File | Lines | Symbols |
|------|-------|----------|
| app.py | 229 | boot sequence, with st.sidebar 106-181, reminder checks 186-191, pg = st.navigation({...}) 194-227, render_page_header(pg), pg.run() 229 |
| utils.py | 307 | inject_mobile_css, get_server_port, get_lan_urls, qr_png; the rest is re-exported from domain/, ui/ and infra/ |
| domain/money.py | - | SUPPORTED_CURRENCIES, DEFAULT_RATES, APP_PORT, TLS_ENABLED, BACKUP_RETENTION_DAYS, get_rates |
| infra/networking.py | - | address detection and QR code behind the utils wrappers |
| ui/shell.py | 39 | render_page_header, PAGE_DESCRIPTIONS |
| app_paths.py | 22 | resource_dir, state_dir, model_dir |
| db.py | 5166 | init_db, backup_db, get_settings, save_settings, get_engine, BACKUP_DIR, _SETTINGS_DEFAULTS |
| queries.py | 285 | db_version, bump_db_version, get_settings, save_settings |
| rates.py | 117 | refresh_rates_if_due, rates_are_stale, RATES_MAX_AGE_DAYS, _fetch_cached |
| .streamlit/config.toml | 75 | [theme], [theme.light], [theme.dark] and sidebar palettes, [server] address=0.0.0.0 maxUploadSize 10, [browser] gatherUsageStats false |
| Dockerfile | 26 | FROM python:3.12-slim, EXPOSE 8501, HEALTHCHECK .../_stcore/health, USER appuser |
| compose.yaml | 30 | services.app (127.0.0.1:8501), services.caddy, ALLOW_REGISTRATION env, app-data volume |
| gamification.py | — | render_gamification_sidebar, get_earned_milestones, award_new_milestones, award_custom_milestones |
| notifications.py | — | check_and_send_budget_alerts, check_and_send_bill_reminders, check_and_send_weekly_summary, check_loan_reminders |
| market_data.py | — | maybe_refresh_in_background |
| github_backup.py | — | maybe_auto_backup |

Imperative module-level code; no classes. Re-executed on every Streamlit rerun.

## 3. Internal Architecture
```
Streamlit rerun -> app.py top-to-bottom
  33 st.set_page_config(page_title, page_icon, layout='wide', initial_sidebar_state='auto')
  39 inject_mobile_css()                          utils.py  <style> badge/form/expander + @media 768px
  40 init_db()                                    db.py  Base.metadata.create_all + _migrate (guard _MIGRATED)
  41 backup_db()                                  db.py  WAL-safe src.backup(dst) once/day via BACKUP_DIR/.last_backup
  44 if not require_auth(): st.stop()             auth.py  re-calls init_db; renders login if unauthenticated
  48 user_id/display_name <- st.session_state     seeded by render_login_page on login
  50 db_version init if absent                    fallback 0 pre-login
  52 st.session_state.settings = get_settings()   db.py  fresh dict(_SETTINGS_DEFAULTS) if no row
  55 settings,_ = refresh_rates_if_due()          rates.py  stale>=3d -> _fetch_cached (30m) Frankfurter->open.er-api
  59 maybe_auto_backup()  (try/warn)              github_backup.py  daily GH backup, never blocks UI
  65 if not onboarding_complete (default False): render_onboarding(); st.stop()
  69 settings/rates alias + rates -> st.session_state.rates
  76 _expenses/_income/_savings/_budgets/_loans snapshots (single fetch, reused)
  81 get_earned_milestones -> award_new_milestones / award_custom_milestones -> toast/balloons
 106 with st.sidebar:  display_name header, DC select, expanders (Exchange rates, Rewards, Phone access), logout
 186 check_and_send_bill_reminders / budget_alerts / loan_reminders / weekly_summary
 191 maybe_refresh_in_background()                 market_data.py  daily portfolio refresh (background)
 194 pg = st.navigation({group: [st.Page(...)]})  grouped dict
 228 render_page_header(pg)                       ui/shell.py  title, icon and one-line description
 229 pg.run()                                     dispatch to app_pages/*.py
```
Lines 44 and 65 are hard gates (st.stop()); nothing below executes unauthenticated or pre-onboarding. The onboarding gate comes after the hydration of the settings.

## 4. Important Symbols
| Symbol | File:Line | Role |
|--------|-----------|------|
| st.set_page_config | app.py:33 | First Streamlit call; wide layout, auto sidebar |
| inject_mobile_css | utils.py:243 | Emits badge/form/expander CSS + mobile breakpoint 768px; sidebar min-width 240px |
| init_db | db.py:993 | create_all + _migrate once per process (_MIGRATED flag); force_migrate for tests |
| backup_db | db.py:4603 | Daily WAL-safe backup; force=True for manual; prunes BACKUP_RETENTION_DAYS 30 |
| require_auth | auth.py:293 | Calls init_db; returns bool; renders login page on False |
| get_settings (db) | db.py:3901 | Fresh read; returns dict(_SETTINGS_DEFAULTS) when no UserSettings row |
| get_settings (queries) | queries.py:275 | Thin fresh wrapper (always read fresh) |
| save_settings (queries) | queries.py:280 | _db_save_settings -> refresh st.session_state.settings -> bump_db_version |
| refresh_rates_if_due | rates.py:93 | Merges fetch_live_rates into currency_rates + rates_updated_at |
| maybe_auto_backup | github_backup.py | Lazy import in try; warning only on ImportError |
| SUPPORTED_CURRENCIES | domain/money.py:14 | 12 codes {EUR, RSD:din,...} drives the sidebar select |
| get_rates | domain/money.py:52 | DEFAULT_RATES merged with validated settings.currency_rates via _valid_rate |
| TLS_ENABLED | domain/money.py:31 | EXPENSE_TRACKER_TLS=='1' selects https scheme for the app (the sync API uses HTTPS unless it is '0', `api.sync_tls_enabled`) |
| get_lan_urls | utils.py:276 | cached 60 s; UDP 8.8.8.8 probe + hostname fallback; filters 127./169.254. (infra/networking.py) |
| get_server_port | utils.py:265 | st.get_option('server.port') -> STREAMLIT_SERVER_PORT -> APP_PORT 8501 |
| qr_png | utils.py:302 | qrcode.make(url) PNG bytes; SVG rejected (ns prefix invisible) |
| state_dir / resource_dir | app_paths.py:12/8 | Writable data dir vs bundled read-only; respects EXPENSE_TRACKER_DATA_DIR, frozen LOCALAPPDATA |
| render_page_header | ui/shell.py:32 | Page title and description for every routed page |
| st.navigation | app.py:194 | Grouped dict -> nav object; pg.run() dispatches |

## 5. Inputs / Outputs
Inputs: st.session_state auth keys, user_settings row, env vars (ALLOW_REGISTRATION, EXPENSE_TRACKER_TLS, STREAMLIT_SERVER_PORT, EXPENSE_TRACKER_DATA_DIR), LAN interfaces (socket), live FX APIs (Frankfurter/open.er-api), BACKUP_DIR/.last_backup marker.

Outputs: CSS injection, DB file creation/migration, timestamped backup file, sidebar HTML (currency select, rate form, QR, logout button), st.navigation dispatch, st.toast/st.balloons, sent_markers dedup, background threads (GH backup, market refresh).

Contract: app.py owns per-rerun hydration; app_pages/*.py only read st.session_state.{settings,rates,dc,user_id,db_version} and queries.* (cached on db_version). settings itself is never cached.

## 6. State & Ownership
| Key | Owner | Mutation | Notes |
|-----|-------|----------|-------|
| authenticated | render_login_page | logout clears | Gate in require_auth |
| user_id | render_login_page | - | FK for all DB queries |
| username / display_name | render_login_page | update_user_display_name | Sidebar header |
| household_id | render_login_page | join/create household | Pages use q.current_household_id, because this value can be old |
| onboarding_complete | render_login_page (from DB) | onboarding.py sets True | Default False gate |
| onboarding_step | render_login_page (0) | onboarding.py | 0 welcome ->1 currency/budget ->2 opening position |
| db_version | app.py | queries.bump_db_version | Mirrors User.data_revision |
| settings | app.py | queries.save_settings | Dict copy; keys from _SETTINGS_DEFAULTS |
| rates | app.py | refresh_rates_if_due | Derived via get_rates |
| dc | app.py | sidebar selectbox | Session-local; persisted on change |
| weekly_summary_sent / pair_code | notifications/sync | - | Cleared in logout |

queries.* cache keys (user_id, db_version) ttl 300 (holdings 120, get_lan_urls 60, _fetch_cached 1800). logout does st.cache_data.clear() + clear_categorizers() (cache_resource ML model must not leak across users).

## 7. Execution Flows

### Flow A — Fresh boot to dashboard
1. st.set_page_config -> inject_mobile_css -> init_db -> backup_db (check .last_backup today).
2. require_auth renders render_login_page (tabs); login submit -> login_user throttled (5/60s, shared local bucket) -> on ok sets 7 keys + st.rerun().
3. Hydration: get_settings fresh -> refresh_rates_if_due checks rates_are_stale (>=3d or never); miss -> _fetch_cached (30m, includes None) merges currency_rates.
4. maybe_auto_backup in try/except (broken import warns, does not disable feature permanently).
5. Onboarding gate: if False -> render_onboarding step 0 hero -> step 1 currency/budget -> step 2 opening position (or no opening balances) -> create_opening_snapshot persists completion -> rerun falls through.
6. Aliases, snapshots, awards, sidebar, reminders, page header, pg.run() -> default dashboard.py.

### Flow B — Sidebar currency and rate race
1. Authenticated rerun passes gates; settings/rates hydrated.
2. DC = st.selectbox from SUPPORTED_CURRENCIES; if DC != dc_default: q.save_settings({default_currency: DC}) -> session refresh. No rerun; value used immediately in st.session_state.dc.
3. Expander "Exchange rates": form rate_form with rsd_val (min 0.0001); submit validates >0 and ==self (NaN guard); race-safe re-read _db_get_settings(user_id) before merge, so concurrent currency_rates edits from Settings page are not clobbered; q.save_settings({currency_rates: fresh_rates}) -> st.rerun(); else st.error.

### Flow C — Phone access panel (experimental) + alerts
1. Expander "Phone access": port = get_server_port() -> urls, hostname = get_lan_urls(port) (cached 60s). Scheme from TLS_ENABLED.
2. If urls: st.code(urls[0]), qr_png(urls[0]) in try (warning + caption fallback, never crashes shell), st.image + st.download_button (key dl_qr), hostname caption if present, experimental notice that points to Settings -> Sync. Else caption run_server.bat hint.
3. Reminders: check_and_send_bill_reminders (recurring+expenses), check_and_send_budget_alerts (expenses+budgets+rates+DC), check_loan_reminders, check_and_send_weekly_summary; maybe_refresh_in_background for holdings.

## 8. Dependencies
- Streamlit >=1.57: st.set_page_config, st.navigation/st.Page, st.cache_data, st.session_state, st.get_option('server.port').
- SQLAlchemy + SQLite/SQLCipher: get_engine WAL/FK/busy_timeout pragmas; BASE_DIR from state_dir().
- qrcode + Pillow for qr_png; absence handled in sidebar try.
- Deploy: .streamlit/config.toml light and dark theme (light: #0F3460 on #FFFFFF, secondaryBackgroundColor #F0F2F6), server.address 0.0.0.0 (LAN), maxUploadSize 10, gatherUsageStats false; Dockerfile 3.12-slim + tesseract, non-root appuser, health /_stcore/health; compose.yaml clamps to 127.0.0.1:8501 behind Caddy, ALLOW_REGISTRATION default false.
- Internal: every app_pages/*.py depends on shell hydration; none call init_db/require_auth themselves.

## 9. Cross-Subsystem Interfaces
| Consumer | Shell provides | Link |
|----------|---------------|------|
| Auth / Onboarding | Boot gates, session seeding, onboarding_complete default | -> auth-and-onboarding.md |
| Queries / DB | settings/rates/db_version hydration, bump_data_revision | db.py:1721/1730 |
| Currency engine | get_rates, SUPPORTED_CURRENCIES, rate-form race pattern | domain/money.py |
| Notifications | settings, DC, rates, DataFrames; dedup via sent_markers | notifications.py |
| Gamification | Snapshots+settings to render_gamification_sidebar | Milestones |
| Deploy / Sync | get_lan_urls/qr_png/TLS_ENABLED + state_dir/resource_dir | app_paths.py |
| Styling | inject_mobile_css stylesheet | Responsive 768px |

Navigation mapping (app.py:194-227), with the page titles in the same order:
- Overview — dashboard.py (default True) dashboard: Dashboard
- Track — log_expense.py receipt_long, log_income.py payments, savings.py savings, bank_import_view.py account_balance_wallet: Log expense, Log income, Savings goals, Bank import
- Plan — budgets.py savings, recurring.py event_repeat, loans.py account_balance, big_purchases.py shopping_bag, travel.py flight, portfolio.py trending_up: Budgets, Recurring, Loans, Big purchases, Travel budget, Portfolio
- Understand — forecast.py query_stats, insights_view.py lightbulb, ask.py forum: Forecast, Insights, Ask your data
- Play — rewards.py workspace_premium: Rewards & badges
- Household & Data — household.py groups, audit_log.py history, settings.py settings: Household, Audit log, Settings

Dict-key order is render order. Add pages by inserting st.Page entries; no separate router registry.

## 10. Architectural Invariants
1. st.set_page_config is first Streamlit call; any earlier call raises.
2. Gates are terminal: if not require_auth(): st.stop() and if not onboarding_complete: render_onboarding(); st.stop(). No fall-through.
3. Migrations once per process: _MIGRATED flag in init_db; force_migrate=True only for tests re-seeding legacy data.
4. Backup once per day unless force=True; marker BACKUP_DIR/.last_backup; atomic os.replace(tmp,dest); WAL-safe src.backup(dst).
5. Settings never cached; get_settings (queries.py) comment always read fresh.
6. Milestone snapshots computed once per rerun and reused for award + sidebar; doubling ML work is a regression.
7. Rate race guard: re-read _db_get_settings before merging currency_rates; never merge onto stale rates dict.
8. QR failure is non-fatal; warning + caption, never crashes shell.
9. Server binds 0.0.0.0 in config.toml for LAN; compose.yaml re-clamps to loopback + Caddy for public hosting.
10. Sidebar dc and settings refresh is synchronous via queries.save_settings; logout must clear st.cache_data and ML cache_resource.

## 11. Change Impact
| Change | Surfaces | Risk |
|--------|----------|------|
| Add page | app.py nav dict + app_pages/<name>.py | Low |
| Rename nav group | dict keys | Medium — hash URL/bookmark breaks |
| Reorder boot steps | app.py, before the sidebar | High — gate ordering correctness-critical |
| Edit CSS | utils.py:243 | Medium — every page; test 768px breakpoint |
| Change backup retention | domain/money.py:29 / db.py backup_db | Low |
| Expose new env var | compose.yaml + Dockerfile + app.py | Low |
| Alter SUPPORTED_CURRENCIES | sidebar + DEFAULT_RATES + get_rates | High — FX pipeline |
| Change APP_PORT | domain/money.py:30 + config.toml + Dockerfile + compose.yaml | Medium — must stay consistent |

## 12. Agent Modification Rules
- Never move st.set_page_config after any Streamlit call.
- Do not remove st.stop() after auth/onboarding gates.
- Keep _MIGRATED guard; only bypass with explicit test force_migrate.
- Preserve rate-form re-read (_db_get_settings); removing it reintroduces lost-update on currency_rates.
- Wrap new sidebar network/codec calls in try/except like the QR code.
- New pages: st.Page('app_pages/<name>.py', title=..., icon=':material/...:', default?) inside correct group; verify material icon exists.
- Theme goes in .streamlit/config.toml [theme], not inline CSS overrides.
- Docker/compose port must stay consistent with utils.APP_PORT and get_server_port fallback chain.

## 13. Common Tasks Router
| Task | Entry point | Notes |
|------|-------------|-------|
| Add page | app.py:194 | Insert st.Page in correct group; create app_pages/<page>.py and add its text to PAGE_DESCRIPTIONS in ui/shell.py |
| Change currencies | domain/money.py:14 + DEFAULT_RATES | The sidebar and onboarding selects read the same dict |
| Tweak mobile layout | utils.py:243 | Edit @media(max-width:768px); do not globally stack all columns |
| Enable phone TLS | env EXPENSE_TRACKER_TLS | Run make_cert.py first |
| Adjust backup pruning | domain/money.py:29 / db.py:4603 | 30d default; test force=True path |
| Expose LAN | .streamlit/config.toml [server] | Already 0.0.0.0; firewall prompt still required |
| Add sidebar widget | app.py:106-181 | Inside with st.sidebar:; persist via q.save_settings |

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
