"""
Foundation schema characterization (db.py storage layer).

PROVENANCE: regenerated test file. The original ``test_2_foundation_schema.py``
was one of 8 test files destroyed in the 2026-09-07 incident and exists in no
recoverable source. This module re-pins the foundation schema surface as
characterization (Wave-hardening): every assertion here records observed
behavior of the current code — nothing aspirational.

What "foundation" means in this codebase (discovery summary):
  * There is NO numbered migration registry. PRAGMA user_version holds only
    db.SCHEMA_NUMBER, so that the repair of old category names runs once
    (tests/test_schema_number.py). The migration mechanism is: ``init_db()`` = ``Base.metadata.create_all``
    (creates missing tables at full current shape) followed by the ordered,
    imperative statement sequence inside ``db._migrate`` — per-table
    ``ALTER TABLE ADD COLUMN`` batches (``_add_missing_columns``), data
    backfills, nullability rebuilds and ``CREATE [UNIQUE] INDEX IF NOT
    EXISTS`` enforcements. The additive-migrations-only law is observable as:
    re-running the full sequence is idempotent, and a database built by an
    older shape reaches the fresh-install shape without row loss.
  * Sync tests already pin the households.membership_revision retrofit in
    isolation (tests/test_sync_v4.py) and GATE B pins init_db row-level
    idempotency plus the FIN-04/05 marker columns (tests/test_gate_b.py);
    this module pins the whole surface: closed table/column sets, the unique
    and partial indexes the law-critical money paths ride on, behavioral
    constraint enforcement, and the full legacy-upgrade path.

Isolation: the suite-wide throwaway DB comes from tests/conftest.py
(DB_PATH/EXPENSE_TRACKER_DB_KEY are forced there). Rows created here are
user-scoped and removed by the fixtures' teardown (delete_user_account).
The legacy-upgrade test builds its own throwaway DB file under the pytest
temp dir that conftest redirects into the workspace, and deletes it.
"""

import os
import shutil
import tempfile
import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

import db
from auth import hash_password

# ── Expected shapes (closed sets, observed on a fresh install) ───────────────

EXPECTED_TABLES = [
    "audit_log", "big_purchases", "budgets", "custom_milestones",
    "daily_rates", "dashboards",
    "devices", "expenses", "holding_lots", "holding_prices", "holdings",
    "households", "income", "income_allocations", "income_templates", "loans", "ml_feedback_events",
    "ml_models", "mutation_idempotency", "portfolio_transactions", "recurring",
    "salary_raises", "savings", "savings_accounts", "sync_conflicts",
    "sync_extra_fields", "trips",
    "user_milestones", "user_settings", "user_taxonomy", "users",
]

EXPENSES_COLUMNS = frozenset({
    "id", "user_id", "date", "category", "subcategory", "description",
    "amount", "currency", "amount_eur", "recurring", "rec_template_id",
    "loan_id", "loan_payment_type", "loan_surcharge_eur", "trip_id", "notes",
    "suggest_source", "suggest_category", "suggest_confidence",
    "suggest_model_version", "suggest_merchant", "suggest_accepted",
    "suggest_subcategory", "suggest_subcategory_confidence",
    "suggest_subcategory_source", "suggest_subcategory_accepted",
    "is_deleted", "deleted_at", "created_at", "updated_at",
})

SAVINGS_COLUMNS = frozenset({
    "id", "user_id", "date", "goal_name", "target_eur", "deposited",
    "currency", "deposited_eur", "interest_rate", "balance_eur", "notes",
    # FIN-04 idempotency markers: the partial unique indexes below make
    # double-posted interest/settlement impossible at the storage layer.
    "accrual_key", "settlement_ref",
    "is_deleted", "deleted_at", "created_at", "updated_at",
})

INCOME_COLUMNS = frozenset({
    "id", "user_id", "date", "source", "income_type", "hours", "rate",
    "budgeted", "actual", "currency", "budgeted_eur", "actual_eur", "notes",
    "settlement_ref", "template_id",
    "is_deleted", "deleted_at", "created_at", "updated_at",
})

MUTATION_IDEMPOTENCY_COLUMNS = frozenset({
    "id", "actor_id", "operation", "key", "request_hash", "response_json",
    "created_at",
})

BUDGETS_COLUMNS = frozenset({
    "id", "user_id", "year", "month", "category", "subcategory",
    "budgeted_eur",
})

USERS_COLUMNS = frozenset({
    "id", "username", "email", "password_hash", "display_name",
    "household_id", "is_admin", "created_at", "onboarding_complete",
    "data_revision",
})


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def engine():
    """The suite-wide engine, booted (fresh or already-migrated)."""
    db.init_db()
    yield db.get_engine()


@pytest.fixture()
def user(engine):
    """A throwaway user; teardown hard-deletes all user-scoped rows."""
    suffix = uuid.uuid4().hex[:8]
    uid = db.create_user(f"fsz_{suffix}", f"fsz_{suffix}@example.com",
                         hash_password("test1234"), "Foundation Schema")
    yield uid
    db.delete_user_account(uid)


def _columns(engine, table):
    return {c["name"] for c in inspect(engine).get_columns(table)}


def _column(engine, table, name):
    return next(c for c in inspect(engine).get_columns(table)
                if c["name"] == name)


def _indexes(engine, table):
    return {ix["name"]: ix for ix in inspect(engine).get_indexes(table)}


def _index_sql(engine, name):
    """Raw CREATE statement of a named index from sqlite_master."""
    with engine.begin() as conn:
        return conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=:n"),
            {"n": name}).scalar() or ""


# ── Fresh-install shape ──────────────────────────────────────────────────────

class TestFreshInstallShape:
    def test_all_model_tables_exist(self, engine):
        """init_db materializes exactly the declarative model's tables — the
        closed table set the services/sync layers ride on."""
        insp = inspect(engine)
        tables = sorted(insp.get_table_names())
        assert tables == EXPECTED_TABLES
        assert tables == sorted(db.Base.metadata.tables.keys())

    def test_expenses_columns_closed_set(self, engine):
        """The expense ledger's columns are pinned closed: the money triple
        (amount, currency, amount_eur), the loan/trip linkage columns, the ML
        suggestion telemetry block, and the soft-delete/audit stamps."""
        assert _columns(engine, "expenses") == EXPENSES_COLUMNS

    def test_savings_columns_closed_set(self, engine):
        """Savings pins include the FIN-04 accrual/settlement marker columns —
        the storage-level double-posting guard."""
        assert _columns(engine, "savings") == SAVINGS_COLUMNS

    def test_income_columns_closed_set(self, engine):
        assert _columns(engine, "income") == INCOME_COLUMNS

    def test_mutation_idempotency_columns_closed_set(self, engine):
        """Durable retry-safe mutation cache: (actor_id, operation, key) is
        the idempotency scope; request_hash detects divergent retries."""
        assert _columns(engine, "mutation_idempotency") == MUTATION_IDEMPOTENCY_COLUMNS
        for name in ("actor_id", "operation", "key", "request_hash",
                     "response_json", "created_at"):
            assert _column(engine, "mutation_idempotency", name)["nullable"] is False

    def test_scope_table_columns_closed_set(self, engine):
        assert _columns(engine, "budgets") == BUDGETS_COLUMNS
        assert _columns(engine, "users") == USERS_COLUMNS
        # identity columns are NOT NULL
        for name in ("username", "email", "password_hash"):
            assert _column(engine, "users", name)["nullable"] is False

    def test_soft_delete_sentinel_columns(self, engine, user):
        """P3/T4-003: is_deleted is physically NOT NULL with server_default 0
        on the four soft-deleted tables, so raw inserts get the sentinel."""
        for table in ("expenses", "income", "savings", "savings_accounts"):
            col = _column(engine, table, "is_deleted")
            assert col["nullable"] is False, table
        targets = (("expenses", "fsz_sentinel_e", ""),
                   ("income", "fsz_sentinel_i", ""),
                   ("savings", "fsz_sentinel_s", ""),
                   ("savings_accounts", "fsz_sentinel_a", ", goal_name"))
        with engine.begin() as conn:
            for table, tid, extra_cols in targets:
                extra_vals = ", 'G'" if extra_cols else ""
                conn.execute(text(
                    f"INSERT INTO {table} (id, user_id{extra_cols}) VALUES "
                    f"(:i, {int(user)}{extra_vals})"), {"i": tid})
            for table, tid, _ in targets:
                v = conn.execute(text(
                    f"SELECT is_deleted FROM {table} WHERE id = :i"),
                    {"i": tid}).scalar()
                assert v == 0, table
        # rows are user-scoped; the user fixture teardown removes them

    def test_expense_money_columns_default_through_the_orm(self, engine, user):
        """Characterization: the money triple has NO database-level NOT NULL —
        the 0.0/'EUR' defaults are ORM-side (SQLAlchemy column defaults)."""
        assert _column(engine, "expenses", "amount")["nullable"] is True
        assert _column(engine, "expenses", "amount_eur")["nullable"] is True
        with db.get_session() as s:
            row = db.Expense(user_id=user, date=date(2026, 1, 1))
            s.add(row)
            s.flush()
            assert row.amount == 0.0
            assert row.amount_eur == 0.0
            assert row.currency == "EUR"
            assert row.recurring is False
            assert row.is_deleted is False
            s.rollback()


# ── Foundation indexes and unique constraints ────────────────────────────────

class TestFoundationIndexes:
    def test_law_critical_unique_indexes_exist(self, engine):
        """FIN-04 partial unique indexes (interest/settlement double-posting
        guard), the pairing-code and badge indexes, the budget scope index
        and the 2.0 read indexes."""
        sav = _indexes(engine, "savings")
        assert sav["uq_savings_accrual_key"]["unique"] == 1
        assert sav["uq_savings_accrual_key"]["column_names"] == ["accrual_key"]
        assert sav["uq_savings_settlement_ref"]["unique"] == 1
        assert _indexes(engine, "income")["uq_income_settlement_ref"]["unique"] == 1
        dev = _indexes(engine, "devices")
        assert dev["uq_devices_pairing_code"]["unique"] == 1
        assert dev["uq_devices_pairing_code"]["column_names"] == ["pairing_code"]
        ms = _indexes(engine, "user_milestones")
        assert ms["uq_user_milestones"]["unique"] == 1
        assert ms["uq_user_milestones"]["column_names"] == ["user_id", "milestone_id"]
        bud = _indexes(engine, "budgets")
        assert bud["uq_budget_scope"]["unique"] == 1
        assert bud["uq_budget_scope"]["column_names"] == [
            "user_id", "year", "month", "category", "subcategory"]

    def test_partial_index_predicates(self, engine):
        """The partial WHERE clauses are load-bearing: NULL markers must not
        collide, and tombstoned dashboards must not block a new default."""
        sql = _index_sql(engine, "uq_savings_accrual_key").lower()
        assert "unique" in sql and "where accrual_key is not null" in sql
        sql = _index_sql(engine, "uq_savings_settlement_ref").lower()
        assert "where settlement_ref is not null" in sql
        sql = _index_sql(engine, "uq_income_settlement_ref").lower()
        assert "where settlement_ref is not null" in sql
        sql = _index_sql(engine, "uq_devices_pairing_code").lower()
        assert "where pairing_code is not null" in sql
        sql = _index_sql(engine, "uq_dashboard_active_default").lower()
        assert "on dashboards(user_id)" in sql
        assert "where is_default = true and deleted_at is null" in sql

    def test_read_path_indexes_exist(self, engine):
        """User-scoped trip/dashboard/ML-feedback reads and the expense-trip
        join are backed by real indexes."""
        assert "ix_expenses_trip_id" in _indexes(engine, "expenses")
        dash = _indexes(engine, "dashboards")
        for name in ("ix_dashboards_user_id", "ix_dashboards_household_id",
                     "ix_dashboards_scope"):
            assert dash[name]["unique"] == 0, name
        assert "ix_ml_feedback_events_user_id" in _indexes(engine, "ml_feedback_events")

    def test_declared_unique_constraints_present(self, engine):
        """Table-level unique constraints, by reflected name and columns."""
        insp = inspect(engine)
        ucs = {uc["name"]: uc["column_names"]
               for uc in insp.get_unique_constraints("mutation_idempotency")}
        assert ucs["uq_mutation_idempotency_scope"] == ["actor_id", "operation", "key"]
        ucs = {uc["name"]: uc["column_names"]
               for uc in insp.get_unique_constraints("dashboards")}
        assert ucs["uq_dashboard_user_name"] == ["user_id", "name"]
        ucs = {uc["name"]: uc["column_names"]
               for uc in insp.get_unique_constraints("ml_models")}
        assert ucs["uq_ml_model_version"] == ["user_id", "name", "version"]
        ucs = {uc["name"]: uc["column_names"]
               for uc in insp.get_unique_constraints("user_taxonomy")}
        assert ucs["uq_user_taxonomy_pair"] == ["user_id", "category", "subcategory"]
        # column-level uniques from the model
        ucs = {tuple(uc["column_names"])
               for uc in insp.get_unique_constraints("users")}
        assert ("username",) in ucs and ("email",) in ucs


# ── Constraint enforcement (behavioral, at the DB level) ─────────────────────

class TestConstraintEnforcement:
    def test_duplicate_savings_accrual_key_rejected(self, engine, user):
        """FIN-04: the same accrual_key cannot be posted twice; two NULL
        markers (plain rows) coexist because the index is partial."""
        marker = f"savings-interest:{user}:G:2026-01"
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO savings (id, user_id, date, goal_name, accrual_key) "
                "VALUES ('fsz_acc_1', :u, '2026-01-31', 'G', :k)"),
                {"u": user, "k": marker})
            for rid in ("fsz_acc_n1", "fsz_acc_n2"):  # NULLs never collide
                conn.execute(text(
                    "INSERT INTO savings (id, user_id, date, goal_name) "
                    f"VALUES ('{rid}', {int(user)}, '2026-01-31', 'G')"))
        with pytest.raises(IntegrityError) as ei:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO savings (id, user_id, date, goal_name, accrual_key) "
                    "VALUES ('fsz_acc_2', :u, '2026-01-31', 'G', :k)"),
                    {"u": user, "k": marker})
        assert "UNIQUE constraint failed: savings.accrual_key" in str(ei.value)

    def test_duplicate_mutation_idempotency_scope_rejected(self, engine, user):
        """(actor_id, operation, key) is the idempotency scope: a retry with
        the same scope but a different request_hash is rejected, the same key
        under a different operation is a distinct scope, and unknown actors
        are refused by the FK."""
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO mutation_idempotency (actor_id, operation, key, "
                "request_hash, response_json, created_at) "
                "VALUES (:a, 'op', 'k1', 'hash-1', '{}', '2026-01-01 "
                "00:00:00.000000')"), {"a": user})
        with pytest.raises(IntegrityError) as ei:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO mutation_idempotency (actor_id, operation, key, "
                    "request_hash, response_json, created_at) "
                    "VALUES (:a, 'op', 'k1', 'hash-2', '{}', '2026-01-01 "
                    "00:00:00.000000')"), {"a": user})
        assert ("UNIQUE constraint failed: mutation_idempotency.actor_id, "
                "mutation_idempotency.operation, mutation_idempotency.key"
                ) in str(ei.value)
        with engine.begin() as conn:  # different operation -> different scope
            conn.execute(text(
                "INSERT INTO mutation_idempotency (actor_id, operation, key, "
                "request_hash, response_json, created_at) "
                "VALUES (:a, 'op2', 'k1', 'hash-1', '{}', '2026-01-01 "
                "00:00:00.000000')"), {"a": user})
        with pytest.raises(IntegrityError) as ei:  # FK on actor_id
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO mutation_idempotency (actor_id, operation, key, "
                    "request_hash, response_json, created_at) "
                    "VALUES (2147483646, 'op', 'kX', 'hash-1', '{}', "
                    "'2026-01-01 00:00:00.000000')"))
        assert "FOREIGN KEY constraint failed" in str(ei.value)

    def test_duplicate_budget_scope_rejected(self, engine, user):
        """One budget row per (user, year, month, category, subcategory)."""
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO budgets (user_id, year, month, category, "
                "subcategory, budgeted_eur) VALUES (:u, 2026, 1, "
                "'Food & Dining', 'Groceries', 100)"), {"u": user})
            conn.execute(text(  # a different category is a different scope
                "INSERT INTO budgets (user_id, year, month, category, "
                "subcategory, budgeted_eur) VALUES (:u, 2026, 1, "
                "'Transport', '', 50)"), {"u": user})
        with pytest.raises(IntegrityError) as ei:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO budgets (user_id, year, month, category, "
                    "subcategory, budgeted_eur) VALUES (:u, 2026, 1, "
                    "'Food & Dining', 'Groceries', 200)"), {"u": user})
        assert ("UNIQUE constraint failed: budgets.user_id, budgets.year, "
                "budgets.month, budgets.category, budgets.subcategory"
                ) in str(ei.value)

    def test_users_username_and_email_unique(self, engine, user):
        with engine.begin() as conn:
            me = conn.execute(text(
                "SELECT username, email FROM users WHERE id = :u"),
                {"u": user}).one()
        with pytest.raises(IntegrityError) as ei:
            db.create_user(me.username,
                           f"fsz_{uuid.uuid4().hex[:8]}@example.com",
                           hash_password("test1234"), "Dup Username")
        assert "UNIQUE constraint failed: users.username" in str(ei.value)
        with pytest.raises(IntegrityError) as ei:
            db.create_user(f"fsz_{uuid.uuid4().hex[:8]}", me.email,
                           hash_password("test1234"), "Dup Email")
        assert "UNIQUE constraint failed: users.email" in str(ei.value)

    def test_foreign_keys_enforced_on_user_scoped_rows(self, engine, user):
        """The engine's connect pragmas turn foreign_keys ON: an expense
        without a real owner is rejected at the storage layer."""
        with pytest.raises(IntegrityError) as ei:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO expenses (id, user_id, date, amount, currency, "
                    "amount_eur) VALUES ('fsz_orphan', 2147483646, "
                    "'2026-01-01', 1.0, 'EUR', 1.0)"))
        assert "FOREIGN KEY constraint failed" in str(ei.value)

    def test_expense_trip_fk_on_delete_set_null(self, engine, user):
        """#14: deleting a trip must NULL the surviving expenses' trip_id
        (ON DELETE SET NULL), never cascade-delete ledger rows."""
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO trips (id, user_id, name, start_date) "
                "VALUES ('fsz_trip', :u, 'Trip', '2026-07-01')"), {"u": user})
            conn.execute(text(
                "INSERT INTO expenses (id, user_id, date, amount, currency, "
                "amount_eur, trip_id) VALUES ('fsz_trip_exp', :u, "
                "'2026-07-02', 10.0, 'EUR', 10.0, 'fsz_trip')"), {"u": user})
        fks = inspect(engine).get_foreign_keys("expenses")
        trip_fk = next(fk for fk in fks if fk["constrained_columns"] == ["trip_id"])
        assert trip_fk["referred_table"] == "trips"
        assert (trip_fk.get("options") or {}).get("ondelete", "").upper() == "SET NULL"
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM trips WHERE id = 'fsz_trip'"))
        with engine.begin() as conn:
            v = conn.execute(text(
                "SELECT trip_id FROM expenses WHERE id = 'fsz_trip_exp'")).scalar()
        assert v is None

    def test_dashboard_single_active_default_enforced(self, engine, user):
        """uq_dashboard_active_default is partial: one live default per user;
        a tombstoned default does not block a new one."""
        def _insert(did, deleted_at=None):
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO dashboards (id, user_id, name, scope, "
                    "definition_json, definition_version, revision, is_default, "
                    "created_at, updated_at, deleted_at) VALUES (:i, :u, :n, "
                    "'PERSONAL', '{}', 1, 0, 1, :t, :t, :d)"),
                    {"i": did, "u": user, "n": f"fsz-{did}",
                     "t": datetime(2026, 1, 1), "d": deleted_at})
        _insert("fsz_dash_a")
        _insert("fsz_dash_b", deleted_at=datetime(2026, 1, 2))  # tombstone: ok
        with pytest.raises(IntegrityError) as ei:
            _insert("fsz_dash_c")
        # SQLite reports partial-unique-index violations by column only —
        # the tombstoned insert above proves it is the partial index (and
        # not uq_dashboard_user_name) that fires here.
        assert "UNIQUE constraint failed: dashboards.user_id" in str(ei.value)


# ── Data integrity ────────────────────────────────────────────────────────────

class TestDataIntegrity:
    def test_unicode_round_trip(self, user):
        """utf-8 content survives the write/read path byte-exact (categories,
        descriptions, notes carry user text in three scripts + emoji)."""
        desc = "Kanji 東京 & emoji 🍜 <script>"
        cat = "Café ☕"
        sub = "Straße – Groß"
        notes = "naïve — ✓"
        eid = db.add_expense(user, {
            "date": date(2026, 3, 1), "category": cat, "subcategory": sub,
            "description": desc, "amount": 4.5, "currency": "EUR",
            "amount_eur": 4.5, "recurring": False, "notes": notes,
        })
        with db.get_session() as s:
            row = s.query(db.Expense).filter(db.Expense.id == eid).one()
            assert row.description == desc
            assert row.category == cat
            assert row.subcategory == sub
            assert row.notes == notes
        df = db.get_expenses(user)  # the app-facing read path
        assert df.iloc[0]["description"] == desc
        assert df.iloc[0]["category"] == cat


# ── Migration mechanism: idempotency and legacy upgrade ──────────────────────

class TestMigrationMechanism:
    def test_migration_sequence_is_idempotent(self, engine):
        """The additive law, observable: running init_db — and the full
        _migrate statement sequence twice more — changes no table set, no
        column set and no row count."""
        insp = inspect(engine)
        tables = sorted(insp.get_table_names())
        with engine.begin() as conn:
            rows_before = {
                t: conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
                for t in tables}
        cols_before = {t: _columns(engine, t) for t in tables}

        db.init_db()
        db._migrate(engine)
        db._migrate(engine)
        db.init_db(force_migrate=True)

        assert sorted(inspect(engine).get_table_names()) == tables
        for t in tables:
            assert _columns(engine, t) == cols_before[t], t
        with engine.begin() as conn:
            for t in tables:
                n = conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
                assert n == rows_before[t], t

    def test_legacy_database_upgrade_reaches_fresh_shape(self, engine):
        """A database built by an older shape (the tables above minus exactly
        the columns today's _add_missing_columns batches add, before the
        nullability/FK retrofits) is upgraded to the fresh-install column
        sets by init_db's create_all + _migrate sequence — the observable
        form of additive-migrations-only."""
        tmp = tempfile.mkdtemp(prefix="foundation_schema_legacy_")
        legacy_path = os.path.join(tmp, "legacy.db")
        leg_engine = None
        try:
            con = db._sqlite_module().connect(legacy_path, check_same_thread=False)
            try:
                db._keyed_pragmas(con)
                con.executescript(_LEGACY_DDL)
                con.execute(
                    "INSERT INTO users (username, email, password_hash) "
                    "VALUES ('fsz_legacy', 'fsz_legacy@example.com', 'h')")
                con.execute(
                    "INSERT INTO expenses (id, user_id, date, category, "
                    "description, amount, currency, amount_eur, is_deleted) "
                    "VALUES ('fsz_legacy_exp', 1, '2025-01-05', 'Food & Dining', "
                    "'Lidl', 12.5, 'EUR', 12.5, NULL)")
                con.commit()
            finally:
                con.close()

            leg_engine = create_engine(
                f"sqlite:///{legacy_path}", module=db._sqlite_module(),
                connect_args={"check_same_thread": False})

            @event.listens_for(leg_engine, "connect")
            def _keyed(dbapi_conn, _):
                db._keyed_pragmas(dbapi_conn)

            # init_db's exact sequence: create missing tables, then migrate.
            db.Base.metadata.create_all(leg_engine)
            db._migrate(leg_engine)
            db._migrate(leg_engine)  # re-runnable, per the additive law

            fresh = inspect(engine)
            upgraded = inspect(leg_engine)
            for table in ("users", "households", "expenses", "income",
                          "savings", "savings_accounts", "recurring", "trips"):
                assert _columns(leg_engine, table) == _columns(engine, table), table
            assert sorted(upgraded.get_table_names()) == sorted(fresh.get_table_names())

            # nullability retrofits landed (legacy tables were rebuilt)
            assert _column(leg_engine, "trips", "revision")["nullable"] is False
            assert _column(leg_engine, "households",
                           "membership_revision")["nullable"] is False
            # the expense->trip FK retrofit landed with its delete policy
            trip_fk = next(fk for fk in upgraded.get_foreign_keys("expenses")
                           if fk["constrained_columns"] == ["trip_id"])
            assert trip_fk["referred_table"] == "trips"
            assert (trip_fk.get("options") or {}).get("ondelete",
                                                      "").upper() == "SET NULL"
            # the FIN-04 partial unique indexes were enforced on the legacy file
            assert "uq_savings_accrual_key" in _indexes(leg_engine, "savings")
            assert "uq_savings_settlement_ref" in _indexes(leg_engine, "savings")
        finally:
            if leg_engine is not None:
                leg_engine.dispose()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_legacy_upgrade_preserves_data_and_backfills(self, engine):
        """Upgrading must not lose rows: the legacy user and expense survive,
        data_revision is backfilled by the additive default, and the P3
        sentinel NULL is_deleted is normalized to 0."""
        tmp = tempfile.mkdtemp(prefix="foundation_schema_legacy_data_")
        legacy_path = os.path.join(tmp, "legacy.db")
        leg_engine = None
        try:
            con = db._sqlite_module().connect(legacy_path, check_same_thread=False)
            try:
                db._keyed_pragmas(con)
                con.executescript(_LEGACY_DDL)
                con.execute(
                    "INSERT INTO users (username, email, password_hash) "
                    "VALUES ('fsz_legacy2', 'fsz_legacy2@example.com', 'h')")
                con.execute(
                    "INSERT INTO expenses (id, user_id, date, category, "
                    "description, amount, currency, amount_eur, is_deleted) "
                    "VALUES ('fsz_legacy2_exp', 1, '2025-02-05', 'Transport', "
                    "'Petrol', 40.0, 'EUR', 40.0, NULL)")
                con.commit()
            finally:
                con.close()

            leg_engine = create_engine(
                f"sqlite:///{legacy_path}", module=db._sqlite_module(),
                connect_args={"check_same_thread": False})

            @event.listens_for(leg_engine, "connect")
            def _keyed(dbapi_conn, _):
                db._keyed_pragmas(dbapi_conn)

            db.Base.metadata.create_all(leg_engine)
            db._migrate(leg_engine)

            with leg_engine.begin() as conn:
                u = conn.execute(text(
                    "SELECT username, data_revision FROM users")).one()
                assert u.username == "fsz_legacy2"
                assert u.data_revision == 0  # ADD COLUMN DEFAULT 0 backfill
                exp = conn.execute(text(
                    "SELECT description, is_deleted FROM expenses "
                    "WHERE id = 'fsz_legacy2_exp'")).one()
                assert exp.description == "Petrol"
                assert exp.is_deleted == 0  # sentinel NULL normalized once
        finally:
            if leg_engine is not None:
                leg_engine.dispose()
            shutil.rmtree(tmp, ignore_errors=True)


# ── Legacy fixture DDL ────────────────────────────────────────────────────────
# An "older-shape" install: every table below is missing exactly the columns
# that db._migrate's _add_missing_columns batches add today; columns the
# migration does NOT add (deleted_at, savings_accounts.updated_at,
# trips.participants_json/checklist_json) are present, i.e. this represents
# an install created after those features shipped. The upgrade test pins
# that THIS gap is closed to the fresh shape by the current migration.

_LEGACY_DDL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username VARCHAR UNIQUE NOT NULL,
    email VARCHAR UNIQUE NOT NULL,
    password_hash VARCHAR NOT NULL,
    display_name VARCHAR,
    household_id INTEGER,
    is_admin BOOLEAN,
    created_at DATETIME,
    onboarding_complete BOOLEAN
);
CREATE TABLE households (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR NOT NULL,
    invite_code VARCHAR UNIQUE,
    created_at DATETIME
);
CREATE TABLE expenses (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    date DATE,
    category VARCHAR,
    subcategory VARCHAR,
    description VARCHAR,
    amount FLOAT,
    currency VARCHAR,
    amount_eur FLOAT,
    recurring BOOLEAN,
    notes VARCHAR,
    is_deleted BOOLEAN,
    deleted_at DATETIME,
    created_at DATETIME
);
CREATE TABLE income (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    date DATE,
    source VARCHAR,
    budgeted FLOAT,
    actual FLOAT,
    currency VARCHAR,
    budgeted_eur FLOAT,
    actual_eur FLOAT,
    notes VARCHAR,
    is_deleted BOOLEAN,
    deleted_at DATETIME,
    created_at DATETIME
);
CREATE TABLE savings (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    date DATE,
    goal_name VARCHAR,
    target_eur FLOAT,
    deposited FLOAT,
    currency VARCHAR,
    deposited_eur FLOAT,
    interest_rate FLOAT,
    balance_eur FLOAT,
    notes VARCHAR,
    is_deleted BOOLEAN,
    deleted_at DATETIME,
    created_at DATETIME
);
CREATE TABLE savings_accounts (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    goal_name VARCHAR NOT NULL,
    name VARCHAR,
    amount FLOAT,
    currency VARCHAR,
    amount_eur FLOAT,
    annual_rate FLOAT,
    start_date DATE,
    maturity_date DATE,
    status VARCHAR,
    notes VARCHAR,
    is_deleted BOOLEAN,
    deleted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE recurring (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    category VARCHAR,
    subcategory VARCHAR,
    description VARCHAR,
    amount FLOAT,
    currency VARCHAR,
    amount_eur FLOAT,
    notes VARCHAR,
    active BOOLEAN
);
CREATE TABLE trips (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    name VARCHAR,
    destination VARCHAR,
    start_date DATE,
    end_date DATE,
    envelope_eur FLOAT,
    dest_currency VARCHAR,
    participants_json JSON,
    checklist_json JSON,
    created_at DATETIME,
    updated_at DATETIME
);
"""
