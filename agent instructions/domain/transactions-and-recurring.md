# Transactions & Recurring — Ledger Reference

> **Note (2026-12-28):** the Streamlit app was removed (NJO-19, ADR-035). Passages below about `app.py`, `app_pages/`, `queries.py`,
> `insights.py`, `st.*` or a rerun are history. `bank_import.py` is now `services/bank_import_commands.py`. The calculations, the rules and the "Desktop app" notes are current.

> **Sources:** `app_pages/log_expense.py`, `app_pages/log_income.py`, `app_pages/recurring.py`, `app_pages/audit_log.py`, `services/commands.py`, `db.py` (Expense/Income/Recurring/IncomeTemplate/AuditLog + `add/update/soft_delete/restore`), `finance.py:derive_hourly_rate`, `domain/periods.py:filter_started_templates, unlogged_templates`, `domain/taxonomy.py`, `domain/money.py:MAX_AMOUNT`, `queries.py:recurring/audit`
>
> **Desktop app:** the same areas are `LiveActivityPage` + `ExpenseHistory`, `IncomePage`, `RecurringSection` (on the Plan page) and `AuditLogPage` in `desktop_ui/src/app/`. Routes: `server/desktop/activity_mutations.py` (`/activity/*`), `income.py` (`/income/*`), `plan_actions.py` (`/plan/recurring*`), `audit_log.py`. Services: `services/commands.py`, `income_commands.py`, `recurring_commands.py`, `undo.py`. The sections below describe the Streamlit pages unless they say otherwise.

---

## 1. Purpose

This subsystem owns the **core transaction ledger**: every expense and income row, the monthly recurring-template system that spawns expenses, and the immutable audit trail of all mutations. It is the highest-churn surface of the app — every import, loan payment, receipt scan, and sync write ends here — and the source of truth for forecasting, insights, budgets, gamification, and notifications.

---

## 2. Source Scope

| File | Lines | Role |
|------|-------|------|
| `app_pages/log_expense.py` | 801 | Expense entry form with category suggestion, pasted order emails, receipt scan with item review, searchable history (`st.data_editor` + Trash checkbox), pagination, trash/restore, Excel export |
| `app_pages/log_income.py` | 642 | Fixed-salary setup, raise history, recurring income cards, one-tap salary, hourly (`hours × rate`), income history + edit dialog |
| `app_pages/recurring.py` | 355 | Template CRUD, draggable board (`ui.board.grouped_board`), due-day logic, "Log now" actual-amount dialog, grouped-order persistence |
| `app_pages/audit_log.py` | 64 | Latest 200 audit rows, JSON pretty-print, action filter, agent-only filter |
| `db.py:Expense` | 373-409 | Table definition (30 columns) |
| `db.py:Income` | 412-434 | Table definition (19 columns) |
| `db.py:Recurring` | 529-546 | Template table (15 columns) |
| `db.py:IncomeTemplate` | 549-564 | Recurring income cards (12 columns) |
| `db.py:AuditLog` | 595-604 | Audit table (8 columns) |
| `db.py` | 1833-4016 | `log_audit, get_expenses, add_expense, update_expense, soft_delete_expense, restore_expense, get_income, add_income, update_income, soft_delete_income, restore_income, get_recurring, add_recurring, update_recurring, get_audit_log` |
| `services/commands.py` | — | `bulk_update_expenses, bulk_soft_delete_expenses, reorder_recurring_items, record_loan_payment, apply_auto_allocations`; each writes in one transaction and bumps the revision |
| `queries.py` | 135-285 | Cached wrappers `expenses/income/recurring/income_templates/audit` + `save_settings` for salary |
| `finance.py:derive_hourly_rate` | 22-60 | Hourly income → work-hours conversion (used by big-purchases quadrant) |
| `domain/periods.py:filter_started_templates` | 106 | Start-month gate for recurring checklist |

---

## 3. Internal Architecture

```text
log_expense.py  ──form──► add_expense ─┐
log_income.py   ──form──► add_income ──┤
recurring.py    ─"Log now"─► add_expense ├─► log_audit ─► bump_data_revision ─► queries cache invalidate
               edit       ─► update_*  ─┤       (log_audit is in the same get_session() context)
                 soft_delete/restore ─┘
history ─► st.data_editor (editable subset) ─► diff ─► services.commands.bulk_update_expenses (one transaction, own bump)
trash section ─► restore_expense
audit_log.py ◄── q.audit(user_id, 200) ◄── get_audit_log (ORDER BY timestamp DESC LIMIT 200)
```

Recurring templates are **immutable history carriers**: editing a template (`update_recurring`) never rewrites already-logged expenses — they keep their own copied `category/amount/description` and only link back via `rec_template_id`. Deactivating a template sets `active=False` rather than deleting it.

---

## 4. Important Symbols

| Symbol | File:Line | Role |
|--------|-----------|------|
| `Expense` | `db.py:373` | SQLAlchemy model — 30 cols incl. `loan_id, trip_id, rec_template_id, suggest_* (ML telemetry), is_deleted/deleted_at` |
| `Income` | `db.py:412` | Model — `source, income_type Salary/Hourly/Bonus / Raise/Freelance/Investment/Rental/Other, hours/rate, budgeted/actual + _eur, notes` |
| `Recurring` | `db.py:529` | Template model — `category, subcategory, description, amount/currency/amount_eur, due_day 1-31/None, start_month YYYY-MM/None, active, sort_order, is_deleted, deleted_at` |
| `AuditLog` | `db.py:595` | `user_id, action CREATE/UPDATE/DELETE/RESTORE, table_name, record_id, details JSON, timestamp, ip_address` |
| `add_expense(user_id, row)` | `db.py:2058` | UUID id, sets all telemetry cols, `log_audit(CREATE, expenses)`, no revision bump inside (caller calls `q.bump_db_version`) |
| `update_expense(user_id, id, updates)` | `db.py:2169` | Scoped `user_id`, cleaned updates, `log_audit(UPDATE)` |
| `soft_delete_expense / restore_expense` | `db.py:2470/2508` | `is_deleted=True + deleted_at=_utcnow()` / inverse, audited |
| `add_income / update_income` | `db.py:2759/2780` | Mirrors expense pattern; income stores both `budgeted/actual` original + `_eur` |
| `soft_delete_income / restore_income` | `db.py:2795/2806` | Soft-delete pair for income |
| `get_expenses(user_id, include_deleted=False)` | `db.py:2006` | `SELECT where user_id && is_deleted flag` → DataFrame via `_to_df` + `_parse_dates` |
| `get_income` | `db.py:2542` | Includes `_fill_income_types` legacy map (`Primary Salary→Salary` etc.) |
| `get_recurring(user_id)` | `db.py:3471` | Returns all templates that are not soft-deleted (active filter lives in UI via `active` col) |
| `add_recurring / update_recurring` | `db.py:3481/3500` | Template CRUD; changing the category clears a subcategory that does not belong to it |
| `get_audit_log(user_id, limit=200)` | `db.py:4016` | Latest N rows desc |
| `log_audit(session, user_id, action, table, id, details)` | `db.py:1833` | Core audit writer — called inside every mutation session before commit |
| `filter_started_templates(df, year, month)` | `domain/periods.py:106` | Drops templates whose `start_month > YYYY-MM` of view month |
| `derive_hourly_rate` | `finance.py:22` | Weighted `actual_eur/hours` or `salary_eur/160` fallback; feeds big-purchases |
| `_LEGACY_INCOME_TYPES` | `db.py:2526` | On-read remap for old `source` labels |
| `MAX_AMOUNT` | `domain/money.py:32` | Cap 1,000,000 — enforced on every amount input |

---

## 5. Inputs / Outputs

| Direction | Shape | Notes |
|-----------|-------|-------|
| **In (forms)** | `{date, category, subcategory ("—"→""), description, amount, currency, notes}` | Currency from dropdown, categories come from `q.effective_categories(user_id)` (the user's own list) |
| **In (enrichment)** | `amount_eur = to_eur(amount, currency, rates)` | Rates from `st.session_state.rates` (see `domain/currency-and-taxonomy.md`) |
| **In (recurring opt)** | `is_rec checkbox → add_recurring row + rec_template_id link` | Orphan recycle: if expense save fails after template creation, template is deactivated |
| **In (loan payment)** | `loan_id, loan_payment_type, loan_surcharge_eur` | Expense row doubles as loan payment (see `domain/planning-and-wealth.md`) |
| **In (OCR telemetry)** | `suggest_source/category/confidence/model_version/merchant/accepted` and four `suggest_subcategory*` cols | 10 nullable cols — measurement-first, never required |
| **Out (DB)** | Single row per mutation, scoped by `user_id` | String UUID PK for Expense/Income/Recurring |
| **Out (history)** | DataFrames sorted desc by date, paginated (25/50/100), searchable/filterable | Expense history uses `st.data_editor` diff + Trash checkbox column |

---

## 6. State & Ownership

| State | Owner | Mutator | Consumer | Persistence |
|-------|-------|---------|----------|-------------|
| Expense rows | `db.Expense` | `add/update/soft_delete/restore_expense` | `q.expenses`, insights, forecasting, budgets, notifications, portfolio loan recompute, household aggregate | `expenses` table, soft-delete via `is_deleted + deleted_at` |
| Income rows | `db.Income` | `add/update/soft_delete/restore_income` | `q.income`, hourly rate, forecast, insights | Same soft-delete semantics |
| Recurring templates | `db.Recurring` | `add_recurring, update_recurring, reorder_recurring_items` (drag-board sort_order/category) | `q.recurring`, monthly checklist, `_unlogged_templates` (notifications) | `recurring.active` flag; no hard delete in UI |
| Salary settings | `UserSettings` | `q.save_settings` | `log_income` fixed-salary UX | Columns `salary_amount/currency/day/active`; raises in `salary_raises` |
| Audit history | `db.AuditLog` | `log_audit` (inside every session) | `q.audit` audit_log page | Append-only; no delete path; `details` JSON string |

**Versioning:** Every write path calls `q.bump_db_version()` (= `db.bump_data_revision`) after success, or the service bumps the revision itself — invalidates all `queries.py` caches sharing the same `data_revision`. Settings are read fresh (uncached) via `queries.get_settings`.

---

## 7. Execution Flows

### Flow A — Log normal expense (with optional recurring)

```text
User fills category → subcategory (— → "") + amount/currency + description + notes
  ├─ tick is_rec?
  │   └─ add_recurring(user_id, {category, subcategory, description, amount, currency, amount_eur, notes, active:true}) → rec_id
  ├─ duplicate guard: (date, description without case and extra spaces, amount_eur rounded to 2 places) in q.expenses → toast "Already saved"
  ├─ add_expense(user_id, {date, category, subcategory, description, amount, currency, amount_eur, recurring=is_rec, rec_template_id=rec_id, notes})
  ├─ on exception && rec_id → update_recurring(rec_id, {active:false}) // recycle orphan
  └─ q.bump_db_version() → balloons → rerun → history appears (q.expenses refreshed)
```

### Flow B — Edit history inline (expense) + Trash

```text
v = q.expenses sorted desc, filtered, paginated
st.data_editor(v[editable cols] + Trash checkbox) → edited DataFrame
  diff each row: _same(a,b) handles NaN/"" equivalence
  "Save changes" → services.commands.bulk_update_expenses (all rows in one transaction; bad rows are reported)
  "Move ticked rows to trash" → services.commands.bulk_soft_delete_expenses (sets is_deleted, deleted_at)
both commands bump the revision themselves
"Recently deleted" expander (below history) → restore_expense → toast → rerun
Excel export → to_excel(df_exp) (with _xl_safe guard)
```

### Flow C — Recurring "Log now" + drag board + due-day badge

```text
active = q.recurring filtered: active==true && filter_started_templates(active, today.year, today.month)
unlogged = domain.periods.unlogged_templates(active, q.expenses, today) // id set (alias notifications._unlogged_templates)
for each template:
  due badge: "paid this month", or due_date_for(due_day, year, month) vs today → overdue/due today/due in Nd
  card = {id, title desc, details "subcat · badge", amount fmt(amount_eur, DC, rates)}
groups = per-category cards in CAT_LIST order then alphabetical tail; the saved group order and collapsed groups come from ui.layout_state
ui.board.grouped_board("recurring_order_{user_id}", groups) → item order, group order, action (fallback: draggable_card_board)
_persist_grouped_order: changed cards → services.commands.reorder_recurring_items (one transaction)
action log → log_template_dialog(row): amount as "Log now" actual (may differ), date; refused when the template is already logged in that month
action edit → edit_template_dialog; remove → update_recurring(active:false)
```

### Flow D — Log income (salary / hourly) + raise detection

Recurring income has its own cards (`income_templates`): "Log now" writes one income row per card and month, guarded by `settlement_ref = tpl:<card>:<year>:<month>`.

```text
Fixed salary form: number amount+currency+payday+active → q.save_settings
One-tap salary: inc_type=Salary → checkbox use_fixed (default true) when salary_active
  use_fixed → actual=salary_amount, cur=salary_currency, date=YYYY-MM-min(salary_day, month_len)
  !use_fixed && → raise_cb checkbox; it counts only when actual > salary_amount+0.005
  hourly: hours×rate computed → actual=budgeted=computed, hours/rate stored
  dedup: (date, income_type, actual_eur) guard
  add_income({date, source=inc_type, income_type, hours, rate, budgeted, actual, currency, budgeted_eur, actual_eur})
  raise_cb → db.record_salary_raise (raise history row + new fixed salary) + toast
  apply_auto_allocations(income) → savings deposits / loan payments by the user's percentages, if enabled
  q.bump_db_version()
```

---

## 8. Dependencies

| Kind | Depends on | Why |
|------|-----------|-----|
| **Internal** | `q.effective_categories`, `filter_started_templates, to_eur, fmt` | Category lists, start-month gate, currency conversion |
| **Other domains** | `persistence/data-model.md` (Expense/Income/Recurring tables) | Source of truth lives there |
| | `persistence/caching-and-revision.md` (queries cache + bump) | Every mutation must invalidate |
| | `persistence/encryption-and-crypto.md` | SQLCipher pragma on every Expense/Income connection |
| | `domain/currency-and-taxonomy.md` (rates, TAXONOMY_MIGRATION remap, MAX_AMOUNT) | Amounts stored dual original+Eur; legacy cats remapped by the database migration and by sync |
| | `domain/planning-and-wealth.md` (loan_id on Expense, salary_day cycle) | Loan payments are expenses; salary cycle uses salary_day |
| | `intelligence/forecasting-and-anomalies.md` (categorizer retrain on expenses) | A new expense set gives a new model candidate at the next hourly training; the activated model keeps serving |
| | `connectivity/notifications-and-market-data.md` (_unlogged_templates) | Bill-reminder logic |
| **External libs** | `streamlit (st.data_editor, st.dialog, st.toast), pandas, calendar` | Editor/pagination/date math |

---

## 9. Cross-Subsystem Interfaces

```text
Log Expense form ─category list─► domain/currency-and-taxonomy (CATEGORIES, to_eur, MAX_AMOUNT)
         │
         ├─to_eur────► domain/currency-and-taxonomy (rates from app-shell)
         └─add_expense─► persistence/data-model (Expense table, log_audit) ─► persistence/caching-and-revision (bump)
                                          │
                                          ├─e ─► intelligence/forecasting → categorizer cache invalidate
                                          └─e ─► connectivity/notifications (_unlogged_templates) + insights

Recurring template ─filter_started_templates─► domain/currency-and-taxonomy
                 ─grouped_board─► persistence/data-model (sort_order, category)
                 ─"Log now"──► add_expense (rec_template_id link, actual≠expected allowed)

Income form ─salary_* settings──► persistence/data-model (UserSettings) via queries.save_settings
          ─derive_hourly_rate──► domain/planning-and-wealth (big-purchases quadrant)
```

Links: [currency-and-taxonomy](../domain/currency-and-taxonomy.md), [caching-and-revision](../persistence/caching-and-revision.md), [data-model](../persistence/data-model.md), [planning-and-wealth](../domain/planning-and-wealth.md), [forecasting-and-anomalies](../intelligence/forecasting-and-anomalies.md), [notifications](../connectivity/notifications-and-market-data.md)

---

## 10. Architectural Invariants

- **User-scoped every call:** all `add/update/delete/get` filter `user_id` — no cross-user access even via sync/MCP. Violated only if caller forgets the predicate (tests cover).
- **Soft-delete only:** history rows are never hard-deleted; `is_deleted + deleted_at` + `include_deleted` flag on reads. Trash section restores via `is_deleted=False, deleted_at=None`.
- **Audit inside transaction:** `log_audit(session, ...)` shares the same `get_session()` context as the mutation — atomic commit or both rolled back.
- **Bump once for every success:** commands in `services/` bump the revision themselves; a legacy page that calls `db.*` directly calls `q.bump_db_version()` after each `add/update/delete/restore` and after salary settings save. Forgetting it leaves `st.cache_data` stale across sessions/household.
- **Template immutability:** editing a `Recurring` row never mutates already-logged `expenses` — they hold their own snapshot (diagnostic in edit dialog caption guarantees this expectation).
- **Orphan recycle:** recurring creation is not transactional with expense creation; on expense failure the orphan template is deactivated (`active:false`) rather than left dangling.
- **Duplicate guard:** `date+description (case and spaces normalized)+amount_eur rounded 2dp` — prevents double-submit on rerun; income uses `date+income_type+actual_eur`.
- **Subcategory sentinel:** UI "—" always stored as `""`; required for budget unique constraint (bare category = `subcategory=""`) and category remap code.
- **Start-month gate:** `start_month` is `"YYYY-MM"` string or `None`; `filter_started_templates` hides not-yet-started templates in checklist but `get_recurring` still returns them.
- **EUR dual storage:** original `amount/currency` kept alongside `amount_eur` for display/history; conversion via `to_eur` at write time — rates at read time only affect formatting (`fmt`), not stored Eur.

---

## 11. Change-Impact Guidance

| Changing | Must check |
|----------|-----------|
| Adding a column to Expense/Income | `db.py` model + `_EXP_COLS/_INC_COLS` + `add_*/update_*` whitelist + `_to_df` column lists + `log_expense/log_income` forms + `queries.py` no extra handling (DataFrame passthrough) + `sync_core.FIELD_SCHEMAS` + `api.py` caps + `mcp_server.py` if writable via MCP |
| Amount representation | `utils.to_eur / fmt`, `MAX_AMOUNT`, duplicate guard rounding, `finance.annuity_payment` unrelated, `to_excel` formatting, every test touching amounts |
| Soft-delete semantics | `get_expenses/include_deleted`, history Trash checkbox, `test_entry_editing`, sync include_deleted snapshot, audit log DELETE vs TRASH distinction |
| Recurring scheduling | `due_day` 0/None semantics, `filter_started_templates`, ``draggable_card_board`` grouped-order validation, `notifications._unlogged_templates` (description+amount legacy fallback), loan payment templates |
| Income types | `INCOME_SOURCES/TYPES`, `_LEGACY_INCOME_TYPES`, `finance.derive_hourly_rate` hourly branch, salary raise checkbox logic, household income not aggregated here |

---

## 12. Agent Modification Rules

- **Preserve soft-delete contract:** never add hard-delete paths; always expose restore alongside delete; a restore bumps the revision in the same way as the delete.
- **Keep duplicate guards:** if adding fields that affect identity (e.g., currency), update the dedup predicate in both `log_expense.py:499` and `log_income.py:462`.
- **Never bypass audit:** new mutations go into a command in `services/`, which calls `log_audit` in the same session as the write, or calls a `db.add/update/delete` helper that does. Don't write rows from a page, a route or `mcp_server.py`.
- **Use existing telemetry cols** for any suggestion-rating feature: cols `suggest_*` already exist (nullable); don't add new tables without removing legacy telemetry first.
- **Respect sentinel:** subcategory "—" → `""` on save; round-trip must stay consistent or budgets/recurring queries break.
- **Pagination state:** new filters must call `_reset_hist_page` and respect `exp_hist_page` clamping after deletions.
- **Tests to run:** `pytest tests/test_entry_editing.py tests/test_recurring.py tests/test_income.py tests/test_db.py -q`.
- **Preload before editing:** this file + `../persistence/data-model.md` + `../persistence/caching-and-revision.md` + `../domain/currency-and-taxonomy.md`. For recurring checklist also load `../connectivity/notifications-and-market-data.md`.

---

## 13. Common Tasks Router

| Task | Load this + | Also load |
|------|-------------|-----------|
| Fix expense history pagination/edit/trash | this file | `persistence/caching-and-revision.md`, `domain/currency-and-taxonomy.md` |
| Change income types / hourly math / raise flow | this file | `domain/planning-and-wealth.md` (quadrant), `persistence/data-model.md` |
| Modify recurring checklist / drag board / due badges | this file | `connectivity/notifications-and-market-data.md`, `domain/currency-and-taxonomy.md` |
| Add new ledger column or OCR telemetry | this file | `persistence/data-model.md`, `connectivity/sync-and-household.md`, `persistence/caching-and-revision.md` |
| Change duplicate guard or amount validation | this file | `domain/currency-and-taxonomy.md` (MAX_AMOUNT, to_eur), `persistence/data-model.md` |
| Audit log retention / new action type | this file | `persistence/data-model.md`, `app-shell/shell-and-navigation.md` (audit viewer) |

*Last verified on 2026-12-28 against `restore/main` at 617f525.*
