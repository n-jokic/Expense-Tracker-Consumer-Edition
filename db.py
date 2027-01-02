"""
db.py — SQLite + SQLAlchemy database layer for Expense Tracker v3.
All data operations are scoped to user_id.
"""

import os
import time
import uuid
import json
import secrets
import string
import sqlite3
import re
import logging
import threading
from functools import wraps
from contextlib import contextmanager, nullcontext
from datetime import datetime, date, timezone, timedelta
from decimal import Decimal

import pandas as pd
from sqlalchemy import (
    create_engine, Column, Integer, String, Float, Boolean, JSON,
    DateTime, Date, ForeignKey, Text, event, UniqueConstraint, CheckConstraint,
    text, func, or_, select, update
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import (
    declarative_base, deferred, sessionmaker, relationship, Session
)
from sqlalchemy.orm.attributes import flag_modified

from crypto import sqlcipher_key_pragma
from app_paths import file_lock, state_dir
from domain.dashboard_identity import canonical_dashboard_id, dashboard_id_matches

try:
    from sqlcipher3 import dbapi2 as sqlcipher_dbapi  # wheels: sqlcipher3-wheels
except Exception:  # pragma: no cover - import failure surfaces in _sqlite_module
    sqlcipher_dbapi = None

logger = logging.getLogger(__name__)

_ML_LIFECYCLE_LOCK = threading.RLock()


def _ml_lifecycle(func):
    @wraps(func)
    def guarded(*args, **kwargs):
        from ml.registry import _PERSIST_LOCK, _persist_guard
        with _ML_LIFECYCLE_LOCK, _PERSIST_LOCK, _persist_guard():
            return func(*args, **kwargs)
    return guarded

# ── Engine & session setup ────────────────────────────────────────────────────

BASE_DIR = str(state_dir())
# Tests override DB_PATH/BACKUP_DIR before importing this module (see
# tests/conftest.py) so the live database is never touched by the suite.
DB_PATH  = os.environ.get("DB_PATH") or os.path.join(BASE_DIR, "expense_tracker.db")
_DB_DIR = os.path.dirname(os.path.abspath(DB_PATH))
BACKUP_DIR = os.environ.get("BACKUP_DIR") or os.path.join(
    _DB_DIR if os.environ.get("DB_PATH") else BASE_DIR, "backups")

# Override with e.g. postgresql+psycopg2://user:pass@host/db when hosting.
DATABASE_URL = os.environ.get("DATABASE_URL")

_engine  = None
_Session = None
Base     = declarative_base()

# ── At-rest encryption (SQLCipher) ────────────────────────────────────────────
# The whole SQLite file is encrypted with a raw key derived (SHA-256) from the
# master secret in crypto.py. EXPENSE_TRACKER_NO_ENCRYPT=1 opts out (e.g. for
# exotic hosts); PostgreSQL via DATABASE_URL is never encrypted here.
_ENCRYPT = os.environ.get("EXPENSE_TRACKER_NO_ENCRYPT", "").strip().lower() \
    not in ("1", "true", "yes", "on")
_SQLITE_HEADER = b"SQLite format 3\x00"
_ENCRYPTION_LOCK = os.path.join(_DB_DIR, ".db-encrypting")
_ENCRYPTION_DONE = False


def _utcnow():
    return datetime.now(timezone.utc)


def _sqlite_module():
    """The DBAPI module for SQLite: SQLCipher when encryption is enabled."""
    if not _ENCRYPT:
        return sqlite3
    if sqlcipher_dbapi is None:
        raise RuntimeError(
            "Database encryption requires the 'sqlcipher3-wheels' package. "
            "Install dependencies with:  pip install -r requirements.txt")
    return sqlcipher_dbapi


def _keyed_pragmas(con):
    """Apply the encryption key + safety pragmas to a raw connection."""
    if _ENCRYPT:
        con.execute(f"PRAGMA key = {sqlcipher_key_pragma()}")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")


def _raw_connect(path=None):
    """A raw DBAPI connection with the same key/pragmas as the engine.

    Used by backup_db and by tests that must read DB files directly."""
    module = _sqlite_module()
    con = module.connect(path or DB_PATH, check_same_thread=False)
    _keyed_pragmas(con)
    return con


def _file_is_plaintext(path):
    """True when the file starts with the SQLite magic header (ciphertext
    SQLCipher files have a random salt there instead)."""
    try:
        with open(path, "rb") as f:
            return f.read(16) == _SQLITE_HEADER
    except OSError:
        return False


def _wait_for_migration_lock(timeout_s: int = 600) -> bool:
    """Block while another process is encrypting the database.

    Returns True when this process may proceed (lock gone or stale-removed).
    Returns False when the lock is still FRESHLY held at the deadline —
    another process is actively migrating, so the caller must NOT start its
    own migration (two migrators would write the same temp files). The
    timeout matches the lock's staleness threshold: a slow-but-alive
    migration is waited out instead of being raced."""
    deadline = time.time() + timeout_s
    while os.path.exists(_ENCRYPTION_LOCK) and time.time() < deadline:
        try:
            if time.time() - os.path.getmtime(_ENCRYPTION_LOCK) > 600:
                os.remove(_ENCRYPTION_LOCK)  # stale lock from a crash
                return True
        except OSError:
            pass
        time.sleep(0.5)
    return not os.path.exists(_ENCRYPTION_LOCK)


def _migrate_plaintext_to_encrypted():
    """One-time, crash-safe conversion of a plaintext DB to SQLCipher.

    Uses the SQLCipher-documented export path: the plaintext copy is
    ATTACHed with an empty key and sqlcipher_export() copies its schema and
    data into a fresh keyed database. The original file is replaced only
    after the encrypted file has been verified, so a failure at any point
    leaves the plaintext database intact and working.
    """
    os.makedirs(BASE_DIR, exist_ok=True)
    # Exclusive creation: if another process grabs the lock in the instant
    # between the caller's wait loop and here, we must NOT truncate its lock
    # file and migrate against it — retry coordination instead.
    try:
        fd = os.open(_ENCRYPTION_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except FileExistsError:
        raise FileExistsError(
            "database encryption is already running in another process")
    tmp_plain = f"{DB_PATH}.migrating"
    tmp_enc = f"{DB_PATH}.enc-new"
    try:
        # 1. Checkpoint WAL, then take a WAL-safe plaintext copy.
        src = sqlite3.connect(DB_PATH)
        try:
            src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            orig_tables = src.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            dst = sqlite3.connect(tmp_plain)
            try:
                with dst:
                    src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        # 2. Build the encrypted database: sqlcipher_export copies the
        # plaintext schema + data into a fresh keyed database.
        con = sqlcipher_dbapi.connect(tmp_enc, check_same_thread=False)
        try:
            con.execute(f"PRAGMA key = {sqlcipher_key_pragma()}")
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(f"ATTACH DATABASE '{tmp_plain}' AS plaintext KEY ''")
            try:
                con.execute("SELECT sqlcipher_export('main', 'plaintext')")
                # The export does not copy the schema number.
                number = con.execute("PRAGMA plaintext.user_version").fetchone()[0]
                con.execute(f"PRAGMA main.user_version = {number}")
            finally:
                con.execute("DETACH DATABASE plaintext")
            table_count = con.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            con.commit()
            # Move WAL frames into the main file so the moved file is
            # self-contained (the -wal file is not moved along).
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
        if _file_is_plaintext(tmp_enc):
            raise RuntimeError("encryption migration did not produce ciphertext")
        if table_count != orig_tables:
            raise RuntimeError(
                f"encryption migration verification failed "
                f"({table_count} tables vs {orig_tables} expected)")
        # 3. Swap the verified encrypted file into place.
        os.replace(tmp_enc, DB_PATH)
        for suffix in ("-wal", "-shm"):
            for base in (DB_PATH, tmp_enc):
                try:
                    os.remove(base + suffix)
                except OSError:
                    pass
        # The plaintext working copy must not outlive the migration.
        try:
            os.remove(tmp_plain)
        except OSError:
            pass
        logger.info("database encrypted at rest (SQLCipher) — migration complete")
    except Exception as e:
        for tmp in (tmp_plain, tmp_enc):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise RuntimeError(
            f"Failed to encrypt the database: {e}. The original database is "
            "unchanged; the app will keep working with "
            "EXPENSE_TRACKER_NO_ENCRYPT=1 until this is resolved.") from e
    finally:
        try:
            os.remove(_ENCRYPTION_LOCK)
        except OSError:
            pass


def _ensure_db_encrypted():
    """Make sure the on-disk DB is ciphertext before the engine connects.

    Fresh DBs are created encrypted by the engine itself; existing plaintext
    DBs are converted once (guarded by a lock file so concurrent processes —
    app, sync API, MCP — cannot race). Already-encrypted DBs are verified
    with the key so a key mismatch fails with a clear message.
    """
    global _ENCRYPTION_DONE
    if _ENCRYPTION_DONE or not _ENCRYPT:
        return
    if not os.path.exists(DB_PATH):
        _ENCRYPTION_DONE = True
        return
    if not _file_is_plaintext(DB_PATH):
        # Already ciphertext (or an empty/corrupt file). Verify the key.
        try:
            con = _raw_connect()
            try:
                con.execute("SELECT count(*) FROM sqlite_master").fetchone()
            finally:
                con.close()
            _ENCRYPTION_DONE = True
            return
        except Exception as e:
            msg = str(e).lower()
            if "not a database" in msg or "encrypted" in msg or "key" in msg:
                raise RuntimeError(
                    "The database is encrypted but the key does not match. "
                    "Set EXPENSE_TRACKER_DB_KEY or restore data/.secret_key "
                    "from your backup.") from e
            raise
    for _attempt in range(2):
        if not _wait_for_migration_lock():
            raise RuntimeError(
                "Another process is encrypting the database right now — "
                "wait a moment and reload the page.")
        if not _file_is_plaintext(DB_PATH):
            _ENCRYPTION_DONE = True  # another process finished migrating
            return
        try:
            _migrate_plaintext_to_encrypted()
            _ENCRYPTION_DONE = True
            return
        except FileExistsError:
            continue  # lost the lock race — re-check after the other process
    raise RuntimeError(
        "Another process is encrypting the database right now — "
        "wait a moment and reload the page.")


class NewerDatabaseError(RuntimeError):
    pass


def _stop_at_newer_file(number):
    if number > SCHEMA_NUMBER:
        raise NewerDatabaseError(
            f"A newer version of Expense Tracker made this database (schema {number}, "
            f"this version knows {SCHEMA_NUMBER}). Nothing was changed. "
            "Install the newest version of the app to open it.")


def _check_file_number():
    """Before the engine opens the file, so that an old version of the app writes nothing."""
    if not os.path.exists(DB_PATH):
        return
    con = sqlite3.connect(DB_PATH) if _file_is_plaintext(DB_PATH) else _raw_connect()
    try:
        number = con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()
    _stop_at_newer_file(number)


def get_engine():
    global _engine
    if _engine is None:
        if DATABASE_URL:
            _engine = create_engine(DATABASE_URL)
        else:
            os.makedirs(BASE_DIR, exist_ok=True)
            if _file_is_plaintext(DB_PATH):
                _check_file_number()  # the encryption below replaces the file
            _ensure_db_encrypted()
            _check_file_number()
            _engine = create_engine(
                f"sqlite:///{DB_PATH}",
                module=_sqlite_module(),
                connect_args={"check_same_thread": False})
            # Key + WAL + FK + busy timeout for concurrent access (SQLite only)
            @event.listens_for(_engine, "connect")
            def _on_connect(dbapi_conn, _):
                _keyed_pragmas(dbapi_conn)
        event.listen(_engine, "commit", _before_commit)
    return _engine


def _before_commit(conn):
    """The clock can be set back while the app runs. The next sync can come after the old,
    wrong time, so the transaction of a change also drops the cursors that hide it (NJO-186)."""
    # Before the migration, `devices` can lack columns. SQLite opens no transaction to read.
    if _MIGRATED and getattr(conn.connection.dbapi_connection, "in_transaction", True):
        _forget_future_cursors(conn)


def _get_session_factory():
    global _Session
    if _Session is None:
        # expire_on_commit=False: rows are converted to dicts/DataFrames AFTER
        # the session closes, so refreshing expired attributes on detached
        # instances would raise DetachedInstanceError.
        _Session = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _Session


@contextmanager
def get_session():
    Session = _get_session_factory()
    session = Session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ── Models ────────────────────────────────────────────────────────────────────

class Household(Base):
    __tablename__ = "households"
    id          = Column(Integer, primary_key=True, autoincrement=True)
    name        = Column(String, nullable=False)
    invite_code = Column(String, unique=True)
    # #21b: creator manages the member list and the sharing config.
    owner_id    = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # #21b: per-area visibility for members: hidden | visible | editable
    # ('expenses' is always editable — it is the ledger itself).
    share_prefs = Column(JSON, nullable=True)
    membership_revision = Column(Integer, nullable=False, default=0,
                                 server_default=text("0"))
    created_at  = Column(DateTime, default=_utcnow)
    members     = relationship("User", back_populates="household",
                               foreign_keys="User.household_id")


class User(Base):
    __tablename__ = "users"
    id                  = Column(Integer, primary_key=True, autoincrement=True)
    username            = Column(String, unique=True, nullable=False)
    email               = Column(String, unique=True, nullable=False)
    password_hash       = Column(String, nullable=False)
    display_name        = Column(String)
    household_id        = Column(Integer, ForeignKey("households.id"), nullable=True)
    is_admin            = Column(Boolean, default=False)
    created_at          = Column(DateTime, default=_utcnow)
    onboarding_complete = Column(Boolean, default=False)
    # Random per-account namespace prevents a deleted/recreated SQLite row id
    # from inheriting another user's cached (user_id, revision) reads. Keep it
    # below 2^53 so mobile/JSON clients retain integer precision.
    data_revision       = Column(Integer, default=lambda: secrets.randbits(52) or 1)
    household           = relationship("Household", back_populates="members",
                                       foreign_keys=[household_id])


class Expense(Base):
    __tablename__ = "expenses"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    date         = Column(Date)
    category     = Column(String)
    subcategory  = Column(String, default="")
    description  = Column(String)
    amount       = Column(Float, default=0.0)
    currency     = Column(String, default="EUR")
    amount_eur   = Column(Float, default=0.0)
    recurring    = Column(Boolean, default=False)
    rec_template_id = Column(String, nullable=True)  # links to recurring.id when logged from a template
    loan_id      = Column(String, nullable=True)     # links to loans.id when logged as a loan payment
    loan_payment_type = Column(String, default="regular")  # regular | early
    loan_surcharge_eur = Column(Float, default=0.0)
    trip_id      = Column(String, ForeignKey("trips.id", ondelete="SET NULL"),
                           nullable=True, index=True)
    notes        = Column(String, default="")
    # ML suggestion telemetry (measurement-first): which pipeline suggested
    # the category, its confidence/model version, the normalized merchant,
    # and whether the user accepted or corrected it.
    suggest_source        = Column(String, nullable=True)   # classifier | keywords
    suggest_category      = Column(String, nullable=True)
    suggest_confidence    = Column(Float, nullable=True)
    suggest_model_version = Column(Integer, nullable=True)
    suggest_merchant      = Column(String, nullable=True)
    suggest_accepted      = Column(Boolean, nullable=True)
    # Subcategory suggestion telemetry (Phase B ML).
    suggest_subcategory           = Column(String, nullable=True)
    suggest_subcategory_confidence = Column(Float, nullable=True)
    suggest_subcategory_source     = Column(String, nullable=True)  # classifier | keywords
    suggest_subcategory_accepted   = Column(Boolean, nullable=True)
    is_deleted   = Column(Boolean, default=False, nullable=False, server_default=text("0"))
    deleted_at   = Column(DateTime, nullable=True)
    created_at   = Column(DateTime, default=_utcnow)
    updated_at   = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class Income(Base):
    __tablename__ = "income"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    date         = Column(Date)
    source       = Column(String)
    income_type  = Column(String, default="Other")  # Salary | Hourly | Bonus / Raise | Freelance | Investment | Rental | Other
    hours        = Column(Float, nullable=True)     # for hourly work
    rate         = Column(Float, nullable=True)     # hourly rate (original currency)
    budgeted     = Column(Float, default=0.0)
    actual       = Column(Float, default=0.0)
    currency     = Column(String, default="EUR")
    budgeted_eur = Column(Float, default=0.0)
    actual_eur   = Column(Float, default=0.0)
    notes        = Column(String, default="")
    # FIN-04 idempotency: settlement_ref on the realized-interest income row
    # ("term-settle:<account_id>") — partial unique index below.
    settlement_ref = Column(String, nullable=True)
    template_id   = Column(String, nullable=True)   # #25: source income_templates.id
    is_deleted   = Column(Boolean, default=False, nullable=False, server_default=text("0"))
    deleted_at   = Column(DateTime, nullable=True)
    created_at   = Column(DateTime, default=_utcnow)
    updated_at   = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class IncomeAllocation(Base):
    """Which income an automatic deposit or loan payment was made from, so
    that deleting the income can offer to undo it. Older ones have no row."""
    __tablename__ = "income_allocations"
    record_id = Column(String, primary_key=True)  # savings.id or expenses.id
    income_id = Column(String, nullable=False, index=True)
    user_id   = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)


class Savings(Base):
    __tablename__ = "savings"
    id            = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id       = Column(Integer, ForeignKey("users.id"), nullable=False)
    date          = Column(Date)
    goal_name     = Column(String)
    target_eur    = Column(Float, default=0.0)
    deposited     = Column(Float, default=0.0)
    currency      = Column(String, default="EUR")
    deposited_eur = Column(Float, default=0.0)
    interest_rate = Column(Float, default=0.0)
    balance_eur   = Column(Float, default=0.0)
    notes         = Column(String, default="")
    # FIN-04 idempotency: accrual_key marks a posted-interest credit row
    # ("savings-interest:<user_id>:<goal>:<YYYY-MM>" — user-scoped, the unique
    # index is global and goal names are only unique per user); settlement_ref
    # marks a term-settlement credit row ("term-settle:<account_id>"). Partial unique
    # indexes (below) make double-posting impossible at the DB level.
    accrual_key    = Column(String, nullable=True)
    settlement_ref = Column(String, nullable=True)
    is_deleted    = Column(Boolean, default=False, nullable=False, server_default=text("0"))
    deleted_at    = Column(DateTime, nullable=True)
    created_at    = Column(DateTime, default=_utcnow)
    updated_at    = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class SavingsAccount(Base):
    """A fixed-term deposit ('savings account') under a savings goal:
    money locked until a maturity date at a fixed annual rate."""
    __tablename__ = "savings_accounts"
    id            = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id       = Column(Integer, ForeignKey("users.id"), nullable=False)
    goal_name     = Column(String, nullable=False)
    name          = Column(String, default="")
    amount        = Column(Float, default=0.0)      # deposit, original currency
    currency      = Column(String, default="EUR")
    amount_eur    = Column(Float, default=0.0)      # deposit, EUR
    annual_rate   = Column(Float, default=0.0)      # percent, compounded monthly
    # FIN-05: optional agreed rate for EARLY withdrawal (percent). None/NULL =
    # no early-withdrawal interest agreed -> early payout is principal only.
    early_annual_rate = Column(Float, nullable=True)
    start_date    = Column(Date)
    maturity_date = Column(Date)
    status        = Column(String, default="active")  # active | closed
    notes         = Column(String, default="")
    is_deleted    = Column(Boolean, default=False, nullable=False, server_default=text("0"))
    deleted_at    = Column(DateTime, nullable=True)
    created_at    = Column(DateTime, default=_utcnow)
    updated_at    = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (
        # One budget row per (user, year, month, category, subcategory);
        # subcategory "" = entire category. Overlaps are never summed.
        UniqueConstraint("user_id", "year", "month", "category", "subcategory",
                         name="uq_budget_scope"),
    )
    id           = Column(Integer, primary_key=True, autoincrement=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    year         = Column(Integer)
    month        = Column(Integer)
    category     = Column(String)
    subcategory  = Column(String, default="")
    budgeted_eur = Column(Float, default=0.0)


class SalaryRaise(Base):
    """C2: history of fixed-salary raises. One row per raise; the CURRENT
    salary still lives in user_settings.salary_amount - this table is the
    audit trail of how it got there (item 5)."""
    __tablename__ = "salary_raises"
    id             = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id        = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount         = Column(Float, nullable=False)          # in `currency`
    currency       = Column(String, default="EUR")
    amount_eur     = Column(Float, nullable=False)
    effective_date = Column(Date, nullable=False)
    note           = Column(Text)
    created_at     = Column(DateTime, default=_utcnow)


class Recurring(Base):
    __tablename__ = "recurring"
    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False)
    category    = Column(String)
    subcategory = Column(String, default="")
    description = Column(String)
    amount      = Column(Float, default=0.0)
    currency    = Column(String, default="EUR")
    amount_eur  = Column(Float, default=0.0)
    due_day     = Column(Integer, nullable=True)   # day of month (1-31); None = no due day
    start_month = Column(String, nullable=True)    # "YYYY-MM" first active month; None = always
    notes       = Column(String, default="")
    active      = Column(Boolean, default=True)
    sort_order  = Column(Integer, default=0)
    # #26 E2: agent-facing template deletes are SOFT so undo can restore.
    is_deleted  = Column(Boolean, default=False, nullable=False, server_default=text("0"))
    deleted_at  = Column(DateTime, nullable=True)


class IncomeTemplate(Base):
    """#25: recurring-income board template, mirroring Recurring. The synced
    'Fixed salary' card keeps UserSettings.salary_* as the source of truth."""
    __tablename__ = "income_templates"
    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False)
    description = Column(String)
    income_type = Column(String, default="Other")
    amount      = Column(Float, default=0.0)
    currency    = Column(String, default="EUR")
    amount_eur  = Column(Float, default=0.0)
    due_day     = Column(Integer, nullable=True)   # day of month (1-31); None = no due day
    start_month = Column(String, nullable=True)
    notes       = Column(String, default="")
    active      = Column(Boolean, default=True)
    sort_order  = Column(Integer, default=0)


class Trip(Base):
    """#14: a planned or past vacation with an EUR envelope, participants and
    a persisted packing checklist."""
    __tablename__ = "trips"
    id               = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id          = Column(Integer, ForeignKey("users.id"), nullable=False)
    name             = Column(String)
    destination      = Column(String, default="")
    start_date       = Column(Date)
    end_date         = Column(Date)
    envelope_eur     = Column(Float, default=0.0)
    envelope_amount  = Column(Float, nullable=True)
    envelope_currency = Column(String, nullable=True)
    envelope_rate    = Column(Float, nullable=True)       # 1 EUR = X envelope currency
    envelope_rate_at = Column(DateTime, nullable=True)
    dest_currency    = Column(String, default="EUR")
    latitude         = Column(Float, nullable=True)
    longitude        = Column(Float, nullable=True)
    geocoded_at      = Column(DateTime, nullable=True)
    archived_at      = Column(DateTime, nullable=True)
    deleted_at       = Column(DateTime, nullable=True)
    revision         = Column(Integer, nullable=False, default=0, server_default=text("0"))
    participants_json = Column(JSON, nullable=True)   # list[str] names
    checklist_json   = Column(JSON, nullable=True)    # list[{text, done}]
    created_at       = Column(DateTime, default=_utcnow)
    updated_at       = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id         = Column(Integer, primary_key=True, autoincrement=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False)
    action     = Column(String)
    table_name = Column(String)
    record_id  = Column(String)
    details    = Column(Text)
    timestamp  = Column(DateTime, default=_utcnow)
    ip_address = Column(String, nullable=True)


class MutationIdempotency(Base):
    """Durable result cache for retry-safe user mutations."""
    __tablename__ = "mutation_idempotency"
    id           = Column(Integer, primary_key=True, autoincrement=True)
    actor_id     = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    operation    = Column(String(80), nullable=False)
    key          = Column(String(128), nullable=False)
    request_hash = Column(String(64), nullable=False)
    response_json = Column(Text, nullable=False)
    created_at   = Column(DateTime, nullable=False, default=_utcnow)
    __table_args__ = (
        UniqueConstraint("actor_id", "operation", "key",
                         name="uq_mutation_idempotency_scope"),
    )


class BigPurchase(Base):
    __tablename__ = "big_purchases"
    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False)
    name        = Column(String)
    category    = Column(String, default="Other")
    price       = Column(Float, default=0.0)
    currency    = Column(String, default="EUR")
    price_eur   = Column(Float, default=0.0)
    usage_hours = Column(Float, default=0.0)   # expected use, hours per month
    importance  = Column(Integer, default=3)    # 1-5
    status      = Column(String, default="wishlist")  # wishlist | saving | bought
    sort_order  = Column(Integer, default=0)
    notes       = Column(String, default="")
    # FIN-06: optional stable funding reference. funding_source is explicit
    # ("unallocated" | "savings_goal"); funding_goal_ref anchors the linked
    # goal via the id of one Savings row, so the link survives goal renames
    # (rename rewrites goal_name, never row ids) and renders gracefully when
    # the goal later vanishes.
    funding_source   = Column(String, nullable=True)
    funding_goal_ref = Column(String, nullable=True)
    # FIN-07: stable expense reference written by the atomic buy command —
    # makes retries idempotent and refunds exact; pre_buy_status remembers the
    # status to restore on refund.
    expense_id    = Column(String, nullable=True)
    pre_buy_status = Column(String, nullable=True)
    created_at  = Column(DateTime, default=_utcnow)


class Loan(Base):
    __tablename__ = "loans"
    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False)
    name        = Column(String)
    principal   = Column(Float, default=0.0)
    currency    = Column(String, default="EUR")
    principal_eur = Column(Float, default=0.0)
    annual_rate = Column(Float, default=0.0)    # percent
    start_date  = Column(Date)
    term_months = Column(Integer, default=12)
    payment_day = Column(Integer, default=1)
    status      = Column(String, default="active")  # active | paid_off
    early_repayment_surcharge_type = Column(String, default="fixed")  # fixed | percent
    early_repayment_surcharge_value = Column(Float, default=0.0)
    notes       = Column(String, default="")
    deleted_at  = Column(DateTime, nullable=True)
    created_at  = Column(DateTime, default=_utcnow)
    updated_at  = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class Holding(Base):
    __tablename__ = "holdings"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    symbol       = Column(String)                # normalized, e.g. AAPL, VWCE.DE
    name         = Column(String, default="")
    quantity     = Column(Float, default=0.0)
    currency     = Column(String, default="EUR")
    cost_total   = Column(Float, default=0.0)    # invested, original currency
    cost_eur     = Column(Float, default=0.0)    # invested, EUR
    last_price   = Column(Float, default=0.0)    # last known price (original currency)
    last_price_date = Column(DateTime, nullable=True)
    deleted_at   = Column(DateTime, nullable=True)
    created_at   = Column(DateTime, default=_utcnow)
    updated_at   = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class HoldingPrice(Base):
    __tablename__ = "holding_prices"
    id         = Column(Integer, primary_key=True, autoincrement=True)
    holding_id = Column(String, ForeignKey("holdings.id"), nullable=False)
    date       = Column(Date, default=date.today)
    price      = Column(Float, default=0.0)       # price in the holding's currency
    quantity   = Column(Float, default=0.0)       # quantity AT SNAPSHOT TIME
    rate       = Column(Float, default=0.0)       # 1 EUR = X in holding currency at snapshot time
    value_eur  = Column(Float, default=0.0)       # quantity * price / rate


class HoldingLot(Base):
    """#15: FIFO cost-basis lot for a holding. Buys append lots; sells consume
    them oldest-first. Backfilled lazily with one initial lot per legacy
    holding so every existing position keeps a complete basis history."""
    __tablename__ = "holding_lots"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    holding_id   = Column(String, ForeignKey("holdings.id"), nullable=False)
    lot_date     = Column(Date, default=date.today)
    quantity     = Column(Float, default=0.0)
    cost_total   = Column(Float, default=0.0)   # remaining basis, original ccy
    cost_eur     = Column(Float, default=0.0)   # remaining basis, EUR
    rate_at_buy  = Column(Float, default=1.0)   # 1 EUR = X in holding ccy
    created_at   = Column(DateTime, default=_utcnow)


class PortfolioTransaction(Base):
    """Immutable trade evidence; Holding remains the current-position projection."""
    __tablename__ = "portfolio_transactions"
    id              = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id         = Column(Integer, ForeignKey("users.id"), nullable=False)
    holding_id      = Column(String, nullable=True)  # retained after a full sale
    broker          = Column(String, default="manual")
    account_ref     = Column(String, default="")
    external_id     = Column(String, nullable=True)
    dedupe_key      = Column(String, unique=True, nullable=False)
    import_batch_id = Column(String, nullable=True)
    side            = Column(String, nullable=False)  # buy | sell
    trade_date      = Column(Date, nullable=False)
    settle_date     = Column(Date, nullable=True)
    symbol          = Column(String, nullable=False)
    name            = Column(String, default="")
    quantity        = Column(Float, default=0.0)
    price           = Column(Float, default=0.0)
    currency        = Column(String, default="EUR")
    fx_rate         = Column(Float, default=1.0)  # 1 EUR = X trade currency
    gross_eur       = Column(Float, default=0.0)
    fees_eur        = Column(Float, default=0.0)
    tax_eur         = Column(Float, default=0.0)
    net_cash_eur    = Column(Float, default=0.0)  # signed cash effect
    basis_eur       = Column(Float, default=0.0)
    lot_allocations = Column(JSON, nullable=True)
    raw_data        = Column(JSON, nullable=True)
    created_at      = Column(DateTime, default=_utcnow)


class Device(Base):
    __tablename__ = "devices"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    name         = Column(String, default="Phone")
    pairing_code = Column(String, nullable=True)   # shown to the user; cleared after pairing
    token_hash   = Column(String, nullable=True)   # sha256 of the device token
    token_expires_at = Column(DateTime, nullable=True)  # token validity window
    paired_over_https = Column(Boolean, default=False)  # else the token was sent in plain text
    created_at   = Column(DateTime, default=_utcnow)
    last_sync_at = Column(DateTime, nullable=True)
    issued_cursors = Column(Text, nullable=True)  # the last ones, separated by spaces


class UserMilestone(Base):
    __tablename__ = "user_milestones"
    id           = Column(Integer, primary_key=True, autoincrement=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    milestone_id = Column(String, nullable=False)
    earned_at    = Column(DateTime, default=_utcnow)


class CustomMilestone(Base):
    """User-created goals with a fun-money reward: a metric + target that is
    evaluated from the user's own data and awarded ONCE when reached."""
    __tablename__ = "custom_milestones"
    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False)
    title       = Column(String, nullable=False)
    metric      = Column(String, nullable=False)
    target      = Column(Float, nullable=False)
    reward      = Column(Float, default=0.0)
    achieved_at = Column(DateTime, nullable=True)
    created_at  = Column(DateTime, default=_utcnow)


class SyncConflict(Base):
    __tablename__ = "sync_conflicts"
    id           = Column(Integer, primary_key=True, autoincrement=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    table_name   = Column(String, nullable=False)
    record_id    = Column(String, nullable=False)
    device_value = Column(JSON, nullable=True)   # what the device wanted to write
    server_value = Column(JSON, nullable=True)   # what the server currently holds
    created_at   = Column(DateTime, default=_utcnow)
    resolved     = Column(Boolean, default=False)


class SyncExtraFields(Base):
    """Fields of a synced record that this version does not know. They are kept
    and returned unchanged, never written to a real column (see sync_core).

    A later version that adds one of these names as a synced column must copy
    the stored values into it: a real column hides the stored value."""
    __tablename__ = "sync_extra_fields"
    table_name = Column(String, primary_key=True)
    record_id  = Column(String, primary_key=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    fields     = Column(JSON, nullable=False)


class DailyRate(Base):
    """Official exchange rate of one day, 1 EUR = rate. The same for all users
    (services/day_rates.py)."""
    __tablename__ = "daily_rates"
    day      = Column(Date, primary_key=True)
    currency = Column(String, primary_key=True)
    rate     = Column(Float, nullable=False)


class UserSettings(Base):
    __tablename__ = "user_settings"
    id               = Column(Integer, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False)
    exchange_rate    = Column(Float, default=117.0)
    default_currency = Column(String, default="EUR")
    monthly_budget   = Column(Float, default=0.0)
    # Per-currency exchange rates: {"USD": 1.08, "RSD": 117.0, ...} (1 EUR = X)
    currency_rates   = Column(JSON, nullable=True)
    # When currency_rates was last refreshed from the live-rate API
    rates_updated_at = Column(DateTime, nullable=True)
    # Fixed salary setup (income page)
    salary_amount    = Column(Float, default=0.0)
    salary_currency  = Column(String, default="EUR")
    salary_day       = Column(Integer, default=1)
    salary_active    = Column(Boolean, default=False)
    # Notifications
    bill_reminder_days = Column(Integer, default=2)
    weekly_summary      = Column(Boolean, default=False)
    weekly_summary_last_sent = Column(Date, nullable=True)
    # Big purchases math
    hourly_rate      = Column(Float, default=0.0)
    # Fun money & travel budgets
    fun_money        = Column(Float, default=0.0)          # monthly allowance, EUR
    fun_categories   = Column(JSON, nullable=True)          # category names in the fun pool
    fun_bonus_amount = Column(Float, default=0.0)          # reward bonus, EUR (legacy view)
    fun_bonus_month  = Column(String, nullable=True)        # "YYYY-MM" the bonus applies to
    fun_bonuses      = Column(JSON, nullable=True)          # {"YYYY-MM": amount} per-month map
    travel_budget    = Column(Float, default=0.0)          # yearly allowance, EUR
    travel_categories = Column(JSON, nullable=True)         # "Category › Subcategory" pairs
    sent_markers     = Column(JSON, nullable=True)          # per-month alert dedupe markers
    email_alerts     = Column(Boolean, default=False)
    alert_email      = Column(String, nullable=True)
    smtp_host        = Column(String, nullable=True)
    smtp_port        = Column(Integer, default=587)
    smtp_user        = Column(String, nullable=True)
    smtp_password_enc = Column(String, nullable=True)
    # GitHub backups (token stored Fernet-encrypted; never exported)
    gh_backup_enabled = Column(Boolean, default=False)
    gh_repo           = Column(String, nullable=True)        # "owner/repo" — private
    gh_token_enc      = Column(String, nullable=True)
    gh_retention_days = Column(Integer, default=14)
    gh_last_backup_at = Column(DateTime, nullable=True)
    gh_last_status    = Column(String, nullable=True)        # "ok" | "error"
    gh_last_error     = Column(String, nullable=True)
    # Optional AI assistant (weekly email paragraph + Insights narrative)
    ai_provider          = Column(String, default="none")     # none | local | api
    ai_local_model       = Column(String, nullable=True)      # GGUF file path
    ai_local_gpu_layers  = Column(Integer, default=-1)        # -1 = all to GPU
    ai_local_context     = Column(Integer, default=4096)      # llm.LOCAL_CONTEXT_SIZES
    ai_api_base          = Column(String, nullable=True)      # OpenAI-compatible
    ai_api_model         = Column(String, nullable=True)
    ai_api_key_enc       = Column(String, nullable=True)      # Fernet-encrypted
    # #22: which external API family the key belongs to. Was historically
    # derived by sniffing ai_api_base — now a first-class persisted column.
    ai_api_kind          = Column(String, nullable=True)      # openai_compatible | anthropic | gemini
    # #26 E4 agent guard rails: mutation confirm threshold + 24h rate counts.
    agent_confirm_threshold_eur = Column(Float, default=500.0)
    agent_call_counts     = Column(JSON, nullable=True)      # list[ISO timestamps]
    # #26 E6: local IMAP poller config. The app password is Fernet-encrypted
    # via crypto.encrypt_str; empty host means the poller is disabled.
    imap_host             = Column(String, nullable=True)
    imap_user             = Column(String, nullable=True)
    imap_app_password_enc = Column(String, nullable=True)   # Fernet-encrypted
    # Persistent UI layout state (folded parts, group order, saved charts) —
    # see services/home_commands.py, plan_layout.py, dashboard_panels.py
    ui_layout            = Column(JSON, nullable=True)
    # C1: user-editable one-tap quick-add presets. List of
    # {id,label,amount,currency,category,subcategory,description}; empty/None
    # => dashboard falls back to its built-in three.
    quick_presets        = Column(JSON, nullable=True)
    # D2 (item 11): % auto-allocation rules applied when income is logged.
    # {"enabled": bool, "targets": [{"type": "goal"|"loan", "ref": str,
    #   "pct": float}, ...]} — None/empty disables the feature.
    auto_alloc_rules     = Column(JSON, nullable=True)
    tax_model            = Column(JSON, nullable=True)   # #15 realized/unrealized tax settings


class MlModel(Base):
    """Evaluated model metadata; training never marks a row active."""
    __tablename__ = "ml_models"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    trained_rows = Column(Integer, nullable=False, default=0)
    trained_at = Column(DateTime, nullable=False, default=_utcnow)
    dataset_fingerprint = Column(String, nullable=False, default="")
    metrics = Column(JSON, nullable=False, default=dict)
    active = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    artifact_path = Column(String, nullable=True)
    artifact_sha256 = Column(String(64), nullable=True)
    pipeline_version = Column(String, nullable=True)
    dataset_revision = Column(String, nullable=True)
    promotion_reason = Column(String, nullable=True)
    # Lifecycle revision, equal on every row of one (user_id, name): each
    # activate/deactivate/discard bumps them all, so a stale client conflicts.
    revision = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # What the version was trained on, so that it can be trained again and keep
    # serving after the expenses change (NJO-62). Read only on demand: large.
    training_rows = deferred(Column(JSON(none_as_null=True), nullable=True))
    __table_args__ = (UniqueConstraint("user_id", "name", "version", name="uq_ml_model_version"),)


class MlFeedbackEvent(Base):
    """Append-only record of a categorization suggestion and user choice."""
    __tablename__ = "ml_feedback_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    expense_id = Column(String, nullable=True)
    raw_description = Column(Text, nullable=False, default="")
    merchant_canonical = Column(String, nullable=False, default="")
    predicted_category = Column(String, nullable=True)
    predicted_confidence = Column(Float, nullable=True)
    selected_category = Column(String, nullable=True)
    suggestion_type = Column(String, nullable=True)
    outcome = Column(String, nullable=True)
    predicted_json = Column(JSON, nullable=True)
    selected_json = Column(JSON, nullable=True)
    model_version = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)


class Dashboard(Base):
    __tablename__ = "dashboards"
    id                = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id           = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name              = Column(String(120), nullable=False)
    scope             = Column(String(10), nullable=False, default="PERSONAL")
    household_id      = Column(Integer, ForeignKey("households.id"), nullable=True, index=True)
    definition_json   = Column(JSON, nullable=False, default=dict)
    definition_version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    revision          = Column(Integer, nullable=False, default=0, server_default=text("0"))
    is_default        = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    created_at        = Column(DateTime, nullable=False, default=_utcnow)
    updated_at        = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    deleted_at        = Column(DateTime, nullable=True)
    __table_args__ = (
        CheckConstraint("scope IN ('PERSONAL', 'HOUSEHOLD')", name="ck_dashboard_scope"),
        CheckConstraint(
            "(scope = 'PERSONAL' AND household_id IS NULL) OR "
            "(scope = 'HOUSEHOLD' AND household_id IS NOT NULL)",
            name="ck_dashboard_household_scope",
        ),
        CheckConstraint("definition_version >= 1", name="ck_dashboard_definition_version"),
        CheckConstraint("revision >= 0", name="ck_dashboard_revision"),
        UniqueConstraint("user_id", "name", name="uq_dashboard_user_name"),
    )


@event.listens_for(Session, "before_flush")
def _validate_dashboard_scope(session, _flush_context, _instances):
    for dashboard in session.new.union(session.dirty):
        if not isinstance(dashboard, Dashboard):
            continue
        if dashboard.scope == "PERSONAL":
            if dashboard.household_id is not None:
                raise ValueError("personal dashboards cannot reference a household")
        elif dashboard.scope == "HOUSEHOLD":
            household_id = session.query(User.household_id).filter(
                User.id == dashboard.user_id).scalar()
            if household_id != dashboard.household_id:
                raise ValueError("household dashboard must use the creator's household")


class UserTaxonomy(Base):
    """#16: per-user editable category/subcategory registry.

    One row per (category, subcategory) pair; a category without subcategories
    keeps a single row with subcategory="". Seeded on first access from
    domain/taxonomy.CATEGORIES; users add/rename/reorder/delete on top."""
    __tablename__ = "user_taxonomy"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    category = Column(String, nullable=False)
    subcategory = Column(String, nullable=False, default="")
    sort_order = Column(Integer, nullable=False, default=0)
    is_deleted = Column(Boolean, nullable=False, default=False,
                        server_default=text("0"))
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    __table_args__ = (UniqueConstraint("user_id", "category", "subcategory",
                                       name="uq_user_taxonomy_pair"),)


# ── Init ──────────────────────────────────────────────────────────────────────

_MIGRATED = False

# Stored in the SQLite file as PRAGMA user_version. 0 = made before the number existed,
# 1 = the old category names are repaired.
# RULE: each change that adds a table or a column, or repairs data, raises it by one.
# init_db makes a backup only when the number of the file is lower, and an older version
# of the app refuses the file only when its number is higher.
SCHEMA_NUMBER = 1


def init_db(force_migrate: bool = False, *, repair_future_cursors: bool = True):
    """Create missing tables and run additive migrations.

    Migrations only run ONCE per process by default (they issue DELETE/UPDATE
    loops otherwise); pass force_migrate=True when a test has re-seeded
    legacy data and needs the migration re-applied. Sync requests defer cursor
    repair until after validating the device token.

    The desktop process and the sync API start together, so a file lock lets one of
    them migrate while the other waits. PostgreSQL has no schema number and no backup.
    """
    global _MIGRATED
    engine = get_engine()
    if _MIGRATED and not force_migrate:
        Base.metadata.create_all(engine)
        return
    sqlite = engine.dialect.name == "sqlite"
    with file_lock(f"{DB_PATH}.migrate.lock") if sqlite else nullcontext():
        number = SCHEMA_NUMBER
        if sqlite:
            with engine.connect() as conn:
                number = conn.exec_driver_sql("PRAGMA user_version").scalar()
                has_tables = conn.exec_driver_sql("SELECT count(*) FROM sqlite_master").scalar()
            _stop_at_newer_file(number)  # a newer version can migrate while this one waits
            if number < SCHEMA_NUMBER and has_tables:
                _backup_before_migration()
        Base.metadata.create_all(engine)
        _migrate(engine)
        if repair_future_cursors:
            forget_future_cursors()
        if number < SCHEMA_NUMBER:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_NUMBER}")
        _MIGRATED = True


def _add_missing_columns(engine, table: str, columns: dict):
    """Additive migration: ALTER TABLE for each missing column (SQLite + Postgres)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    if table not in insp.get_table_names():
        return
    existing = {c["name"] for c in insp.get_columns(table)}
    for name, ddl in columns.items():
        if name not in existing:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _derive_ai_api_kind(engine):
    """#22 one-time backfill: legacy installs stored no ai_api_kind and the
    orchestrator sniffed it from ai_api_base. Persist that derivation once so
    runtime sniffing can be retired. Idempotent — only touches NULL kinds."""
    from sqlalchemy import text as _text
    with engine.begin() as conn:
        conn.execute(_text(
            "UPDATE user_settings SET ai_api_kind = 'anthropic' "
            "WHERE ai_api_kind IS NULL AND ai_api_base IS NOT NULL "
            "AND lower(ai_api_base) LIKE '%anthropic%'"))


def _migrate(engine):
    """Lightweight additive migrations for installs created before new columns.

    Every step runs at each start. _repair_old_category_names stops by itself after
    the first time; the comment at each other step says why it may run again."""
    # Each _add_missing_columns below may run again: it adds only columns that are missing.
    _add_missing_columns(engine, "user_settings", {
        "currency_rates": "JSON",
        "rates_updated_at": "TIMESTAMP",
        "fun_money": "FLOAT DEFAULT 0",
        "fun_categories": "JSON",
        "fun_bonus_amount": "FLOAT DEFAULT 0",
        "fun_bonus_month": "VARCHAR",
        "fun_bonuses": "JSON",
        "travel_budget": "FLOAT DEFAULT 0",
        "travel_categories": "JSON",
        "sent_markers": "JSON",
        "salary_amount": "FLOAT DEFAULT 0",
        "salary_currency": "VARCHAR DEFAULT 'EUR'",
        "salary_day": "INTEGER DEFAULT 1",
        "salary_active": "BOOLEAN DEFAULT 0",
        "bill_reminder_days": "INTEGER DEFAULT 2",
        "weekly_summary": "BOOLEAN DEFAULT 0",
        "weekly_summary_last_sent": "DATE",
        "hourly_rate": "FLOAT DEFAULT 0",
        "gh_backup_enabled": "BOOLEAN DEFAULT 0",
        "gh_repo": "VARCHAR",
        "gh_token_enc": "VARCHAR",
        "gh_retention_days": "INTEGER DEFAULT 14",
        "gh_last_backup_at": "TIMESTAMP",
        "gh_last_status": "VARCHAR",
        "gh_last_error": "VARCHAR",
        "ai_provider": "VARCHAR DEFAULT 'none'",
        "ai_local_model": "VARCHAR",
        "ai_local_gpu_layers": "INTEGER DEFAULT -1",
        "ai_local_context": "INTEGER DEFAULT 4096",
        "ai_api_base": "VARCHAR",
        "ai_api_model": "VARCHAR",
        "ai_api_key_enc": "VARCHAR",
        "ai_api_kind": "VARCHAR",
        "agent_confirm_threshold_eur": "FLOAT DEFAULT 500",
        "agent_call_counts": "JSON",
        "imap_host": "VARCHAR",
        "imap_user": "VARCHAR",
        "imap_app_password_enc": "VARCHAR",
        "ui_layout": "JSON",
        "quick_presets": "JSON",
        "auto_alloc_rules": "JSON",
        "tax_model": "JSON",
    })
    # May run again: fills only an empty ai_api_kind.
    _derive_ai_api_kind(engine)
    _add_missing_columns(engine, "households", {
        "owner_id": "INTEGER",
        "share_prefs": "JSON",
        "membership_revision": "INTEGER DEFAULT 0",
    })
    # May run again: stops when the foreign key exists.
    _ensure_sqlite_household_owner_fk(engine)
    # May run again: fills only empty revisions.
    _backfill_household_membership_revisions(engine)
    # May run again: a column that is already NOT NULL stays as it is.
    _ensure_household_membership_revision_not_null(engine)
    from sqlalchemy import text as _text21
    with engine.begin() as _conn21:
        # Legacy households: the lowest member id becomes the owner (the
        # creator pattern predates the column). May run again: fills only an empty owner.
        _conn21.execute(_text21(
            "UPDATE households SET owner_id = ("
            " SELECT MIN(u.id) FROM users u WHERE u.household_id = households.id)"
            " WHERE owner_id IS NULL"))
    _add_missing_columns(engine, "income", {
        "income_type": "VARCHAR DEFAULT 'Other'",
        "hours": "FLOAT",
        "rate": "FLOAT",
        "template_id": "VARCHAR",
    })
    _add_missing_columns(engine, "recurring", {
        "due_day": "INTEGER",
        "start_month": "VARCHAR",
        "sort_order": "INTEGER DEFAULT 0",
        # #26 E2: reversible recurring-template deletes
        "is_deleted": "BOOLEAN DEFAULT 0",
        "deleted_at": "DATETIME",
    })
    _add_missing_columns(engine, "big_purchases", {
        "sort_order": "INTEGER DEFAULT 0",
        # FIN-06/FIN-07: funding link + stable expense reference
        "funding_source": "VARCHAR",
        "funding_goal_ref": "VARCHAR",
        "expense_id": "VARCHAR",
        "pre_buy_status": "VARCHAR",
    })
    _add_missing_columns(engine, "expenses", {
        "trip_id": "VARCHAR",
        "rec_template_id": "VARCHAR",
        "loan_id": "VARCHAR",
        "loan_payment_type": "VARCHAR DEFAULT 'regular'",
        "loan_surcharge_eur": "FLOAT DEFAULT 0",
        "updated_at": "TIMESTAMP",
        "suggest_source": "VARCHAR",
        "suggest_category": "VARCHAR",
        "suggest_confidence": "FLOAT",
        "suggest_model_version": "INTEGER",
        "suggest_merchant": "VARCHAR",
        "suggest_accepted": "BOOLEAN",
        "suggest_subcategory": "VARCHAR",
        "suggest_subcategory_confidence": "FLOAT",
        "suggest_subcategory_source": "VARCHAR",
        "suggest_subcategory_accepted": "BOOLEAN",
    })
    _add_missing_columns(engine, "trips", {
        "envelope_amount": "FLOAT",
        "envelope_currency": "VARCHAR",
        "envelope_rate": "FLOAT",
        "envelope_rate_at": "TIMESTAMP",
        "latitude": "FLOAT",
        "longitude": "FLOAT",
        "geocoded_at": "TIMESTAMP",
        "archived_at": "TIMESTAMP",
        "deleted_at": "TIMESTAMP",
        "revision": "INTEGER DEFAULT 0",
    })
    # May run again: fills only empty revisions.
    _backfill_trip_revisions(engine)
    # May run again: stops when the column is already NOT NULL.
    _ensure_trip_revision_not_null(engine)
    # May run again: stops when the foreign key exists.
    _ensure_expense_trip_fk(engine)
    # May run again: puts the same constraints back.
    _ensure_postgres_trip_constraints(engine)
    # May run again: adds the foreign key only when it is missing.
    _ensure_postgres_household_owner_fk(engine)
    _add_missing_columns(engine, "ml_feedback_events", {
        "suggestion_type": "VARCHAR",
        "outcome": "VARCHAR",
        "predicted_json": "JSON",
        "selected_json": "JSON",
    })
    _add_missing_columns(engine, "ml_models", {
        "artifact_path": "VARCHAR",
        "artifact_sha256": "VARCHAR(64)",
        "pipeline_version": "VARCHAR",
        "dataset_revision": "VARCHAR",
        "promotion_reason": "VARCHAR",
        "revision": "INTEGER NOT NULL DEFAULT 0",
        "training_rows": "JSON",
    })
    _add_missing_columns(engine, "income", {
        "updated_at": "TIMESTAMP",
        "settlement_ref": "VARCHAR",
    })
    _add_missing_columns(engine, "savings", {
        "updated_at": "TIMESTAMP",
        "accrual_key": "VARCHAR",
        "settlement_ref": "VARCHAR",
    })
    _add_missing_columns(engine, "loans", {
        "early_repayment_surcharge_type": "VARCHAR DEFAULT 'fixed'",
        "early_repayment_surcharge_value": "FLOAT DEFAULT 0",
        "deleted_at": "TIMESTAMP",
        "updated_at": "TIMESTAMP",
    })
    _add_missing_columns(engine, "holdings", {
        "deleted_at": "TIMESTAMP",
        "updated_at": "TIMESTAMP",
    })
    # The real last-edit time of older rows is unknown. Stamp them with the
    # upgrade time, so an offline edit made before it conflicts instead of
    # silently overwriting a PC change. May run again: fills only an empty updated_at.
    with engine.begin() as conn:
        for model in (Loan, Holding):
            conn.execute(model.__table__.update()
                         .where(model.__table__.c.updated_at.is_(None))
                         .values(updated_at=_utcnow()))
    _add_missing_columns(engine, "savings_accounts", {
        "early_annual_rate": "FLOAT",
    })
    _add_missing_columns(engine, "users", {
        "data_revision": "INTEGER DEFAULT 0",
    })
    _add_missing_columns(engine, "holding_prices", {
        "quantity": "FLOAT",
        "rate": "FLOAT",
        "value_eur": "FLOAT",
    })
    _add_missing_columns(engine, "devices", {
        "token_expires_at": "TIMESTAMP",
        "paired_over_https": "BOOLEAN DEFAULT FALSE",
        "issued_cursors": "TEXT",
    })
    # May run again: fills only an empty is_deleted.
    _backfill_soft_delete_nulls(engine)
    _repair_old_category_names(engine)
    # May run again: the unique index leaves no double budgets to delete.
    _enforce_budget_scopes(engine)
    # May run again: creates the index only when it is missing.
    _enforce_pairing_code_uniqueness(engine)
    # May run again: the unique index leaves no double badges to delete.
    _enforce_milestone_uniqueness(engine)
    # May run again: creates the indexes only when they are missing.
    _enforce_idempotency_indexes(engine)
    # May run again: the unique index leaves no second default dashboard to reset.
    _enforce_foundation_indexes(engine)


def _backfill_trip_revisions(engine):
    with engine.begin() as conn:
        conn.execute(text("UPDATE trips SET revision=0 WHERE revision IS NULL"))


def _backfill_household_membership_revisions(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE households SET membership_revision=0 "
            "WHERE membership_revision IS NULL"))


def _ensure_household_membership_revision_not_null(engine):
    """Make the additive membership revision column required on supported DBs."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE households ALTER COLUMN membership_revision SET DEFAULT 0"))
            conn.execute(text(
                "ALTER TABLE households ALTER COLUMN membership_revision SET NOT NULL"))
        return
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import inspect
    revision = next((column for column in inspect(engine).get_columns("households")
                     if column["name"] == "membership_revision"), None)
    if revision is None or revision.get("nullable") is False:
        return
    with engine.connect() as conn:
        old_sql = conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='households'"
        )).scalar()
        if not old_sql:
            return
        indexes = [row[0] for row in conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name='households' AND sql IS NOT NULL"))]
        columns = [row[1] for row in conn.execute(text(
            'PRAGMA table_info("households")'))]
        new_sql = re.sub(
            r"([\"']?membership_revision[\"']?\s+INTEGER)(\s+DEFAULT\s+0)?",
            r"\1 NOT NULL DEFAULT 0", old_sql, count=1, flags=re.IGNORECASE)
        if new_sql == old_sql:
            raise RuntimeError("cannot retrofit households.membership_revision nullability")
        names = ", ".join(f'"{name}"' for name in columns)
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.commit()
        try:
            with conn.begin():
                conn.execute(text(
                    "UPDATE households SET membership_revision=0 "
                    "WHERE membership_revision IS NULL"))
                new_table_sql = re.sub(
                    r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                    r"(?:[\"']households[\"']|households)",
                    "CREATE TABLE households_new", new_sql, count=1,
                    flags=re.IGNORECASE)
                if new_table_sql == new_sql:
                    raise RuntimeError("cannot rename legacy households table for migration")
                conn.execute(text(new_table_sql))
                conn.execute(text(
                    f"INSERT INTO households_new ({names}) SELECT {names} FROM households"))
                conn.execute(text("DROP TABLE households"))
                conn.execute(text("ALTER TABLE households_new RENAME TO households"))
                for index_sql in indexes:
                    conn.execute(text(index_sql))
        finally:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()


def _ensure_trip_revision_not_null(engine):
    """Rebuild legacy SQLite trips tables so revision is physically required."""
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import inspect
    revision = next((column for column in inspect(engine).get_columns("trips")
                     if column["name"] == "revision"), None)
    if revision is None or revision.get("nullable") is False:
        return
    with engine.connect() as conn:
        old_sql = conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='trips'"
        )).scalar()
        indexes = [row[0] for row in conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name='trips' AND sql IS NOT NULL"))]
        columns = [row[1] for row in conn.execute(text("PRAGMA table_info(trips)"))]
        conn.commit()
        if not old_sql:
            return
        new_sql = re.sub(
            r"([\"']?revision[\"']?\s+INTEGER)(\s+DEFAULT\s+0)?",
            r"\1 NOT NULL DEFAULT 0",
            old_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        if new_sql == old_sql:
            raise RuntimeError("cannot retrofit trips.revision nullability")
        names = ", ".join(f'"{name}"' for name in columns)
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.commit()
        try:
            with conn.begin():
                conn.execute(text("UPDATE trips SET revision=0 WHERE revision IS NULL"))
                conn.execute(text(re.sub(
                    r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"']?trips[\"']?",
                    "CREATE TABLE trips_new",
                    new_sql,
                    count=1,
                    flags=re.IGNORECASE,
                )))
                conn.execute(text(
                    f"INSERT INTO trips_new ({names}) SELECT {names} FROM trips"))
                conn.execute(text("DROP TABLE trips"))
                conn.execute(text("ALTER TABLE trips_new RENAME TO trips"))
                for index_sql in indexes:
                    conn.execute(text(index_sql))
        finally:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()


def _ensure_expense_trip_fk(engine):
    """SQLite cannot add a foreign key with ALTER TABLE, so rebuild only
    legacy expenses tables that lack the required trip delete policy."""
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import inspect
    inspector_has_policy = any(
        fk.get("constrained_columns") == ["trip_id"]
        and fk.get("referred_table") == "trips"
        and str((fk.get("options") or {}).get("ondelete", "")).upper() == "SET NULL"
        for fk in inspect(engine).get_foreign_keys("expenses")
    )
    pragma_has_policy = False
    with engine.connect() as probe:
        pragma_has_policy = any(
            len(row) > 6 and row[2] == "trips" and row[3] == "trip_id"
            and str(row[6]).upper() == "SET NULL"
            for row in probe.exec_driver_sql('PRAGMA foreign_key_list("expenses")')
        )
    if inspector_has_policy or pragma_has_policy:
        return
    with engine.connect() as conn:
        old_sql = conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='expenses'"
        )).scalar()
        if not old_sql:
            return
        # Keep the relationship as a table-level constraint.  SQLite accepts
        # an inline reference too, but its SQLAlchemy inspector drops the
        # ON DELETE option for that form.
        new_sql = re.sub(
            r"([\"']?trip_id[\"']?\s+(?:VARCHAR|TEXT)(?:\([^)]*\))?)"
            r"\s+REFERENCES\s+[\"']?trips[\"']?\s*\(\s*[\"']?id[\"']?\s*\)"
            r"(?:\s+ON\s+DELETE\s+\w+)?",
            r"\1",
            old_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        new_sql = re.sub(
            r",\s*(?:CONSTRAINT\s+(?:[\"'][^\"']+[\"']|\w+)\s+)?"
            r"FOREIGN\s+KEY\s*\(\s*[\"']?trip_id[\"']?\s*\)"
            r"\s+REFERENCES\s+[\"']?trips[\"']?\s*\(\s*[\"']?id[\"']?\s*\)"
            r"(?:\s+ON\s+DELETE\s+\w+)?(?:\s+ON\s+UPDATE\s+\w+)?",
            "",
            new_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        close = new_sql.rfind(")")
        if close < 0 or not re.search(r"[\"']?trip_id[\"']?", new_sql, re.IGNORECASE):
            raise RuntimeError("cannot retrofit expenses.trip_id foreign key")
        body = new_sql[:close].rstrip().rstrip(",").rstrip()
        separator = "," if body else ""
        new_sql = (
            f'{body}{separator} FOREIGN KEY ("trip_id") '
            'REFERENCES "trips" ("id") ON DELETE SET NULL'
            f"{new_sql[close:]}"
        )
        indexes = [row[0] for row in conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name='expenses' AND sql IS NOT NULL"))]
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.commit()
        try:
            with conn.begin():
                conn.execute(text(
                    "UPDATE expenses SET trip_id=NULL WHERE trip_id IS NOT NULL "
                    "AND NOT EXISTS (SELECT 1 FROM trips WHERE trips.id=expenses.trip_id)"))
                new_table_sql = re.sub(
                    r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"']?expenses[\"']?",
                    "CREATE TABLE expenses_new",
                    new_sql,
                    count=1,
                    flags=re.IGNORECASE,
                )
                if new_table_sql == new_sql:
                    raise RuntimeError("cannot rename legacy expenses table for foreign-key migration")
                conn.execute(text(new_table_sql))
                columns = [row[1] for row in conn.execute(text("PRAGMA table_info(expenses)"))]
                names = ", ".join(f'"{name}"' for name in columns)
                conn.execute(text(f"INSERT INTO expenses_new ({names}) SELECT {names} FROM expenses"))
                conn.execute(text("DROP TABLE expenses"))
                conn.execute(text("ALTER TABLE expenses_new RENAME TO expenses"))
                for index_sql in indexes:
                    conn.execute(text(index_sql))
        finally:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()


def _ensure_postgres_trip_constraints(engine):
    """Complete trip constraints after additive PostgreSQL migrations."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(text("UPDATE trips SET revision=0 WHERE revision IS NULL"))
        conn.execute(text(
            "UPDATE expenses SET trip_id=NULL WHERE trip_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM trips WHERE trips.id=expenses.trip_id)"))
        conn.execute(text("ALTER TABLE trips ALTER COLUMN revision SET DEFAULT 0"))
        conn.execute(text("ALTER TABLE trips ALTER COLUMN revision SET NOT NULL"))
        constraints = conn.execute(text(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid='expenses'::regclass AND contype='f' "
            "AND pg_get_constraintdef(oid) ILIKE '%trip_id%'" )).scalars().all()
        for name in constraints:
            conn.execute(text(
                f'ALTER TABLE expenses DROP CONSTRAINT "{name.replace(chr(34), chr(34) * 2)}"'))
        conn.execute(text(
            "ALTER TABLE expenses ADD CONSTRAINT fk_expenses_trip_id_trips "
            "FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE SET NULL"))


def _ensure_postgres_household_owner_fk(engine):
    """Repair legacy PostgreSQL households.owner_id without duplicating FKs."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE households SET owner_id=NULL WHERE owner_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM users WHERE users.id=households.owner_id)"))
        exists = conn.execute(text(
            "SELECT 1 FROM pg_constraint WHERE conrelid='households'::regclass "
            "AND contype='f' AND pg_get_constraintdef(oid) ILIKE '%owner_id%' "
            "AND pg_get_constraintdef(oid) ILIKE '%users%' LIMIT 1")).first()
        if not exists:
            conn.execute(text(
                "ALTER TABLE households ADD CONSTRAINT fk_households_owner_id_users "
                "FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE SET NULL"))


def _ensure_sqlite_household_owner_fk(engine):
    """Retrofit owner_id -> users.id for legacy SQLite/SQLCipher files."""
    if engine.dialect.name != "sqlite":
        return
    with engine.connect() as probe:
        has_policy = any(
            len(row) > 6 and row[2] == "users" and row[3] == "owner_id"
            and str(row[6]).upper() == "SET NULL"
            for row in probe.exec_driver_sql('PRAGMA foreign_key_list("households")'))
    if has_policy:
        return
    with engine.connect() as conn:
        old_sql = conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='households'"
        )).scalar()
        if not old_sql:
            return
        new_sql = re.sub(
            r",\s*(?:CONSTRAINT\s+(?:[\"'][^\"']+[\"']|\w+)\s+)?"
            r"FOREIGN\s+KEY\s*\(\s*[\"']?owner_id[\"']?\s*\)"
            r"\s+REFERENCES\s+[\"']?users[\"']?\s*\(\s*[\"']?id[\"']?\s*\)"
            r"(?:\s+ON\s+DELETE\s+\w+)?(?:\s+ON\s+UPDATE\s+\w+)?",
            "", old_sql, count=1, flags=re.IGNORECASE)
        close = new_sql.rfind(")")
        if close < 0 or not re.search(r"[\"']?owner_id[\"']?\s+INTEGER", new_sql,
                                      re.IGNORECASE):
            raise RuntimeError("cannot retrofit households.owner_id foreign key")
        body = new_sql[:close].rstrip().rstrip(",").rstrip()
        new_sql = (f'{body}, FOREIGN KEY ("owner_id") REFERENCES "users" ("id") '
                   f'ON DELETE SET NULL{new_sql[close:]}')
        indexes = [row[0] for row in conn.execute(text(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name='households' AND sql IS NOT NULL"))]
        columns = [row[1] for row in conn.execute(text(
            'PRAGMA table_info("households")'))]
        names = ", ".join(f'"{name}"' for name in columns)
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.commit()
        try:
            with conn.begin():
                conn.execute(text(
                    "UPDATE households SET owner_id=NULL WHERE owner_id IS NOT NULL "
                    "AND NOT EXISTS (SELECT 1 FROM users WHERE users.id=households.owner_id)"))
                new_table_sql = re.sub(
                    r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                    r"(?:[\"']households[\"']|households)",
                    "CREATE TABLE households_new", new_sql, count=1,
                    flags=re.IGNORECASE)
                if new_table_sql == new_sql:
                    raise RuntimeError("cannot rename legacy households table for foreign-key migration")
                conn.execute(text(new_table_sql))
                conn.execute(text(
                    f"INSERT INTO households_new ({names}) SELECT {names} FROM households"))
                conn.execute(text("DROP TABLE households"))
                conn.execute(text("ALTER TABLE households_new RENAME TO households"))
                for index_sql in indexes:
                    conn.execute(text(index_sql))
        finally:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()


def _enforce_idempotency_indexes(engine):
    """FIN-04: partial unique indexes that make interest posting and term
    settlement idempotent at the storage layer — a repeated command with the
    same accrual_key / settlement_ref fails on INSERT instead of double-crediting."""
    from sqlalchemy import text
    statements = (
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_savings_accrual_key "
        "ON savings(accrual_key) WHERE accrual_key IS NOT NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_savings_settlement_ref "
        "ON savings(settlement_ref) WHERE settlement_ref IS NOT NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_income_settlement_ref "
        "ON income(settlement_ref) WHERE settlement_ref IS NOT NULL",
    )
    for stmt in statements:
        with engine.begin() as conn:
            conn.execute(text(stmt))


def _enforce_foundation_indexes(engine):
    """Indexes for 2.0's user-scoped trip and dashboard reads."""
    statements = (
        "CREATE INDEX IF NOT EXISTS ix_expenses_trip_id ON expenses(trip_id)",
        "CREATE INDEX IF NOT EXISTS ix_dashboards_user_id ON dashboards(user_id)",
        "CREATE INDEX IF NOT EXISTS ix_dashboards_household_id ON dashboards(household_id)",
        "CREATE INDEX IF NOT EXISTS ix_dashboards_scope ON dashboards(scope)",
        "CREATE INDEX IF NOT EXISTS ix_ml_feedback_events_user_id "
        "ON ml_feedback_events(user_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_dashboard_active_default "
        "ON dashboards(user_id) WHERE is_default = TRUE AND deleted_at IS NULL",
    )
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE dashboards SET is_default=FALSE WHERE is_default=TRUE "
            "AND deleted_at IS NULL AND id NOT IN ("
            "SELECT MIN(id) FROM dashboards WHERE is_default=TRUE "
            "AND deleted_at IS NULL GROUP BY user_id)"))
    for stmt in statements:
        with engine.begin() as conn:
            conn.execute(text(stmt))


def _enforce_milestone_uniqueness(engine):
    """(user_id, milestone_id) must be unique so INSERT OR IGNORE in
    record_milestones can make badge awards atomic across concurrent
    sessions. Dedupe any pre-existing double rows first."""
    from sqlalchemy import text, inspect
    insp = inspect(engine)
    if "user_milestones" not in insp.get_table_names():
        return
    with engine.begin() as conn:
        conn.execute(text(
            "DELETE FROM user_milestones WHERE id NOT IN ("
            " SELECT MAX(id) FROM user_milestones GROUP BY user_id, milestone_id)"))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_milestones"
            " ON user_milestones (user_id, milestone_id)"))


def _backfill_soft_delete_nulls(engine):
    """Backfill is_deleted=NULL legacy rows (P3 sentinel NULL — T4-003).

    Rows created before the is_deleted column existed or inserted via raw
    sync without the field are stored as NULL. Without COALESCE the default
    filter WHERE is_deleted=0/==False excludes them (SQLite tri-valued
    logic: NULL=0 -> NULL excluded), so history appears to vanish. This
    migration normalizes them to 0 once, and new rows use server_default 0."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    for table in ("expenses", "income", "savings", "savings_accounts"):
        if table not in insp.get_table_names():
            continue
        cols = {c["name"] for c in insp.get_columns(table)}
        if "is_deleted" not in cols:
            continue
        with engine.begin() as conn:
            conn.execute(text(f"UPDATE {table} SET is_deleted=COALESCE(is_deleted,0) WHERE is_deleted IS NULL"))


def _repair_old_category_names(engine):
    """Rewrite the category names of the first versions, once for each file.

    A name like "Personal" can also be an own category of the user, so a second run
    would change the user's data (NJO-193). The desktop app and the sync API start
    together: the write lock and the number in one transaction let only one of them
    do the repair. PostgreSQL has no such number, so the repair does not run there."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if conn.exec_driver_sql("PRAGMA user_version").scalar() >= 1:
            return
        _migrate_taxonomy(conn)
        _migrate_settings_taxonomy(conn)
        conn.exec_driver_sql("PRAGMA user_version = 1")


def _migrate_taxonomy(conn):
    """Rewrite the rows whose category/subcategory pair is an old name."""
    from utils import TAXONOMY_MIGRATION, CATEGORY_RENAMES

    # Expenses and recurring carry (category, subcategory); rewrite in place.
    # The update of an expense also sets its updated_at (onupdate), so the next
    # sync sends it to a phone that synced before.
    for table in (Expense.__table__, Recurring.__table__):
        for old_cat, old_sub, new_cat, new_sub in TAXONOMY_MIGRATION:
            if (old_cat, old_sub) == (new_cat, new_sub):
                continue  # identity mapping — no-op
            conn.execute(table.update()
                         .where(table.c.category == old_cat, table.c.subcategory == old_sub)
                         .values(category=new_cat, subcategory=new_sub))

    # Budgets: two old scopes can collapse into one new scope (e.g. a
    # whole-category "Food & Dining" row and a "Food & Dining › Groceries"
    # row both become "Groceries › Groceries"). Merge by summing so the
    # unique scope constraint is never violated.
    _migrate_budgets_taxonomy(conn)

    # big_purchases stores only a category.
    for old_cat, new_cat in CATEGORY_RENAMES.items():
        if old_cat != new_cat:
            conn.execute(text(
                "UPDATE big_purchases SET category=:nc WHERE category=:oc"),
                {"nc": new_cat, "oc": old_cat})


def _migrate_budgets_taxonomy(conn):
    """Rewrite budget scopes, merging rows whose remapped scopes collide."""
    from utils import remap_category_subcategory

    rows = [dict(r) for r in conn.execute(text(
        "SELECT id, user_id, year, month, category, subcategory, budgeted_eur "
        "FROM budgets")).mappings()]

    # Fast path: nothing to do when no scope actually changes.
    if not any(remap_category_subcategory(r["category"], r["subcategory"])
               != (r["category"], r["subcategory"]) for r in rows):
        return

    # Group every row by its FINAL scope and merge (keep newest id, sum value).
    scopes = {}
    for r in rows:
        nc, ns = remap_category_subcategory(r["category"], r["subcategory"])
        key = (r["user_id"], r["year"], r["month"], nc, ns)
        if key not in scopes:
            scopes[key] = {"ids": [], "total": 0.0}
        scopes[key]["ids"].append(r["id"])
        scopes[key]["total"] += float(r["budgeted_eur"]) if pd.notna(r["budgeted_eur"]) else 0.0

    for (uid, yr, mo, nc, ns), g in scopes.items():
        keep = max(g["ids"])  # newest row survives, matching dedupe semantics
        for rid in g["ids"]:
            if rid != keep:
                conn.execute(text("DELETE FROM budgets WHERE id=:id"),
                             {"id": rid})
        conn.execute(text(
            "UPDATE budgets SET category=:nc, subcategory=:ns, "
            "budgeted_eur=:v WHERE id=:id"),
            {"nc": nc, "ns": ns, "v": g["total"], "id": keep})


def _migrate_settings_taxonomy(conn):
    """Rewrite user_settings fun/travel category pools to the new taxonomy."""
    from utils import remap_fun_categories, remap_travel_categories
    table = UserSettings.__table__
    for row in conn.execute(select(
            table.c.user_id, table.c.fun_categories, table.c.travel_categories)).all():
        changed = {}
        if isinstance(row.fun_categories, list):
            changed["fun_categories"] = remap_fun_categories(row.fun_categories)
        if isinstance(row.travel_categories, list):
            changed["travel_categories"] = remap_travel_categories(row.travel_categories)
        if changed:
            conn.execute(table.update().where(table.c.user_id == row.user_id)
                         .values(**changed))


def _enforce_pairing_code_uniqueness(engine):
    """Pairing codes must be unique while active (NULL once the device has
    paired, so a partial index keeps unpaired devices collision-free)."""
    from sqlalchemy import text, inspect
    insp = inspect(engine)
    if "devices" not in insp.get_table_names():
        return
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_pairing_code"
            " ON devices (pairing_code) WHERE pairing_code IS NOT NULL"))


# ── Shared cache revision ────────────────────────────────────────────────────

def get_data_revision(user_id: int) -> int:
    """The user's shared data revision — every session reads the same value,
    so cached readers invalidate for ALL browser sessions, household members,
    and background jobs the moment any write bumps it."""
    with get_session() as s:
        u = s.query(User).filter(User.id == user_id).first()
        return int(getattr(u, "data_revision", 0) or 0) if u else 0


def bump_data_revision(user_id: int, include_household: bool = True,
                       session=None) -> int:
    """Atomically increment the user's data revision; returns the new value.

    With include_household (default) every household member's revision is
    bumped too, so shared household caches invalidate for all members the
    moment any one of them writes.
    """
    from sqlalchemy import text
    if session is not None:
        ids = [int(user_id)]
        if include_household:
            u = session.query(User).filter(User.id == user_id).first()
            if u and u.household_id:
                ids = [m.id for m in session.query(User)
                       .filter(User.household_id == u.household_id).all()]
        session.query(User).filter(User.id.in_(ids)).update(
            {User.data_revision: func.coalesce(User.data_revision, 0) + 1},
            synchronize_session=False)
        u = session.query(User).filter(User.id == user_id).first()
        if u is None:
            return 0
        # The bulk UPDATE intentionally skips session synchronization. Refresh
        # the returned identity so callers receive the database value even
        # when User was loaded before the bump.
        session.expire(u, ["data_revision"])
        return int(getattr(u, "data_revision", 0) or 0)
    ids = [int(user_id)]
    if include_household:
        with get_session() as s:
            u = s.query(User).filter(User.id == user_id).first()
            if u and u.household_id:
                ids = [m.id for m in s.query(User)
                       .filter(User.household_id == u.household_id).all()]
    engine = get_engine()
    # Try RETURNING path first — single statement both bumps and returns.
    try:
        with engine.begin() as conn:
            params = {f"id{i}": v for i, v in enumerate(ids)}
            placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
            result = conn.execute(text(
                "UPDATE users SET data_revision = COALESCE(data_revision, 0) + 1"
                f" WHERE id IN ({placeholders}) RETURNING id, data_revision"),
                params)
            # Consume EVERY returned row BEFORE the commit: the UPDATE
            # returns one row per bumped member (households > 1), and rows
            # left unfetched keep the SQLite statement in progress — the
            # commit then fails with OperationalError "cannot commit
            # transaction - SQL statements in progress", silently degrading
            # to the fallback below. RETURNING row order is unspecified, so
            # pick the ACTOR's row rather than the first one (the actor is
            # not guaranteed to be ids[0] once household members are
            # included).
            rows = result.fetchall()
            for row in rows:
                if int(row[0]) == int(user_id):
                    return int(row[1])
    except Exception:
        pass
    # Fallback: plain UPDATE then read back via separate connection.
    with engine.begin() as conn:
        params = {f"id{i}": v for i, v in enumerate(ids)}
        placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
        conn.execute(text(
            "UPDATE users SET data_revision = COALESCE(data_revision, 0) + 1"
            f" WHERE id IN ({placeholders})"), params)
    return get_data_revision(user_id)


def _enforce_budget_scopes(engine):
    """Budget scopes are unique: (user, year, month, category, subcategory).

    Existing installs may hold overlapping rows (category-level plus
    subcategory-level for the same month) that were summed together in
    alerts. Dedupe them (keep the newest row per scope) and enforce the
    unique index.
    """
    from sqlalchemy import text, inspect
    insp = inspect(engine)
    if "budgets" not in insp.get_table_names():
        return
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE budgets SET subcategory = '' WHERE subcategory IS NULL"))
        conn.execute(text(
            "DELETE FROM budgets WHERE id NOT IN ("
            "  SELECT MAX(id) FROM budgets"
            "  GROUP BY user_id, year, month, category, subcategory)"))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_budget_scope"
            " ON budgets (user_id, year, month, category, subcategory)"))


# ── Audit helper ──────────────────────────────────────────────────────────────

def _json_default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    return str(o)


def log_audit(session, user_id, action, table_name, record_id, details, ip=None):
    entry = AuditLog(
        user_id=user_id, action=action, table_name=table_name,
        record_id=str(record_id),
        details=json.dumps(details, default=_json_default) if isinstance(details, dict) else str(details),
        ip_address=ip
    )
    session.add(entry)


class IdempotencyConflict(ValueError):
    """The same actor/operation key was reused for a different request."""


class ExpenseMutationConflict(ValueError):
    """The expense version changed before an optimistic mutation committed."""


class MlRevisionConflict(ValueError):
    """The ML model state changed after the caller read it."""

    def __init__(self, expected, current):
        super().__init__("ML models were changed elsewhere — review the "
                         "current models and try again")
        self.expected = expected
        self.current = current


_IDEMPOTENCY_KEY_MAX = 128


def _normalize_idempotency_key(key):
    if key is None:
        return None
    value = str(key).strip()
    if not value or len(value) > _IDEMPOTENCY_KEY_MAX or any(ord(c) < 33 for c in value):
        raise ValueError("invalid idempotency key")
    return value


def _idempotency_operation(operation):
    value = str(operation or "").strip()
    if not value or len(value) > 80:
        raise ValueError("invalid mutation operation")
    return value


def _decode_idempotency_result(row):
    try:
        return json.loads(row.response_json)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("stored mutation result is invalid") from exc


def _claim_idempotency(session, actor_id, operation, key, request_hash):
    key = _normalize_idempotency_key(key)
    if key is None:
        return None, None
    operation = _idempotency_operation(operation)
    request_hash = str(request_hash or "")
    existing = session.query(MutationIdempotency).filter(
        MutationIdempotency.actor_id == actor_id,
        MutationIdempotency.operation == operation,
        MutationIdempotency.key == key,
    ).first()
    if existing is not None:
        if existing.request_hash != request_hash:
            raise IdempotencyConflict("idempotency key reused with a different payload")
        return existing, _decode_idempotency_result(existing)

    marker = MutationIdempotency(
        actor_id=actor_id,
        operation=operation,
        key=key,
        request_hash=request_hash,
        response_json="{}",
    )
    session.add(marker)
    try:
        # The unique scope is the synchronization point for concurrent retries.
        session.flush()
    except IntegrityError:
        # No mutation has run before this claim, so retrying the read is safe.
        session.rollback()
        existing = session.query(MutationIdempotency).filter(
            MutationIdempotency.actor_id == actor_id,
            MutationIdempotency.operation == operation,
            MutationIdempotency.key == key,
        ).first()
        if existing is None:
            raise
        if existing.request_hash != request_hash:
            raise IdempotencyConflict("idempotency key reused with a different payload")
        return existing, _decode_idempotency_result(existing)
    return marker, None


def run_expense_mutation(user_id, operation, idempotency_key, request_hash, mutate):
    """Run an expense mutation and its audit/revision writes in one transaction."""
    with get_session() as session:
        marker, replay = _claim_idempotency(
            session, user_id, operation, idempotency_key, request_hash)
        if replay is not None:
            return replay
        result = dict(mutate(session) or {})
        if result.get("changed"):
            result["revision"] = bump_data_revision(user_id, session=session)
        else:
            result.setdefault("revision", None)
        if marker is not None:
            marker.response_json = json.dumps(
                result, default=_json_default, allow_nan=False, sort_keys=True)
        return result


def get_mutation_idempotency_result(actor_id, operation, key, request_hash):
    """Return a previously committed result for an exact retry, if present."""
    key = _normalize_idempotency_key(key)
    if key is None:
        return None
    operation = _idempotency_operation(operation)
    with get_session() as session:
        row = session.query(MutationIdempotency).filter(
            MutationIdempotency.actor_id == actor_id,
            MutationIdempotency.operation == operation,
            MutationIdempotency.key == key,
        ).first()
        if row is None:
            return None
        if row.request_hash != str(request_hash or ""):
            raise IdempotencyConflict("idempotency key reused with a different payload")
        return _decode_idempotency_result(row)


# ── DataFrame helpers ─────────────────────────────────────────────────────────

def _to_df(rows, columns):
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame([{c: getattr(r, c) for c in columns} for r in rows])


def _parse_dates(df, cols):
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


def utc_ts(v):
    """Normalize any timestamp-ish value to a comparable tz-aware UTC pandas Timestamp.

    SQLite round-trips strip tzinfo while stored values were written aware,
    so naive and aware values coexist in ORM results; sorting them raises
    TypeError. None/NaN sort as the oldest possible instant (#20)."""
    if v is None or (isinstance(v, float) and v != v):  # None or NaN
        return pd.Timestamp.min.tz_localize("UTC")
    ts = pd.Timestamp(v)
    return ts.tz_convert("UTC") if ts.tz is not None else ts.tz_localize("UTC")


# ── Expenses ──────────────────────────────────────────────────────────────────

_EXP_COLS = ["id","user_id","date","category","subcategory","description",
             "amount","currency","amount_eur","recurring","rec_template_id","loan_id",
             "loan_payment_type","loan_surcharge_eur","notes",
             "trip_id",
             "suggest_source","suggest_category","suggest_confidence","suggest_model_version",
             "suggest_merchant","suggest_accepted",
             "suggest_subcategory","suggest_subcategory_confidence",
             "suggest_subcategory_source","suggest_subcategory_accepted",
             "is_deleted","deleted_at","created_at","updated_at"]

def get_expenses(user_id, include_deleted=False):
    with get_session() as s:
        q = s.query(Expense).filter(Expense.user_id == user_id)
        if not include_deleted:
            q = q.filter(Expense.is_deleted.is_not(True))
        rows = q.order_by(Expense.date.desc()).all()
    df = _to_df(rows, _EXP_COLS)
    return _parse_dates(df, ["date", "created_at", "deleted_at"])


def _add_expense_in_session(session, user_id, row, exp_id=None):
    exp_id = str(exp_id or uuid.uuid4())
    trip_id = row.get("trip_id")
    if trip_id is not None and not session.query(Trip.id).filter(
            Trip.id == str(trip_id), Trip.user_id == user_id,
            Trip.deleted_at.is_(None)).first():
        raise ValueError("trip does not belong to user")
    merchant = row.get("suggest_merchant")
    if not merchant:
        try:
            from domain.merchant import normalize_merchant
            merchant = normalize_merchant(str(row.get("description", "")))
        except Exception:
            merchant = str(row.get("description", "")).strip().lower()
    obj = Expense(
        id=exp_id, user_id=user_id,
        date=row.get("date"), category=row.get("category", ""),
        subcategory=row.get("subcategory", ""), description=row.get("description", ""),
        amount=float(row.get("amount", 0)), currency=row.get("currency", "EUR"),
        amount_eur=float(row.get("amount_eur", 0)), recurring=bool(row.get("recurring", False)),
        rec_template_id=row.get("rec_template_id"),
        loan_id=row.get("loan_id"),
        loan_payment_type=row.get("loan_payment_type", "regular"),
        loan_surcharge_eur=float(row.get("loan_surcharge_eur", 0.0) or 0.0),
        trip_id=str(trip_id) if trip_id is not None else None,
        notes=row.get("notes", ""),
        suggest_source=row.get("suggest_source"),
        suggest_category=row.get("suggest_category"),
        suggest_confidence=row.get("suggest_confidence"),
        suggest_model_version=row.get("suggest_model_version"),
        suggest_merchant=merchant,
        suggest_accepted=row.get("suggest_accepted"),
        suggest_subcategory=row.get("suggest_subcategory"),
        suggest_subcategory_confidence=row.get("suggest_subcategory_confidence"),
        suggest_subcategory_source=row.get("suggest_subcategory_source"),
        suggest_subcategory_accepted=row.get("suggest_subcategory_accepted"),
    )
    session.add(obj)
    session.flush()
    return obj


def add_expense(user_id, row):
    with get_session() as session:
        obj = _add_expense_in_session(session, user_id, row)
        log_audit(session, user_id, "CREATE", "expenses", obj.id, row)
        exp_id = obj.id
        merchant = obj.suggest_merchant
    if row.get("suggest_source") and row.get("suggest_category", row.get("_suggest_cat")):
        record_ml_feedback(user_id, {
            "expense_id": exp_id, "raw_description": row.get("description", ""),
            "merchant_canonical": merchant,
            "predicted_category": row.get("suggest_category", row.get("_suggest_cat")),
            "predicted_confidence": row.get("suggest_confidence"),
            "selected_category": row.get("category"),
            "model_version": row.get("suggest_model_version"),
        })
    return exp_id


def _sanitize_expense_updates(session, obj, updates):
    # T4-004: coerce NaN/"nan" strings to '' before setattr (mirrors bank_import:351)
    import pandas as _pd
    sanitized = {}
    for k, v in updates.items():
        if k in ("subcategory", "notes", "category", "currency"):
            if v is None or (isinstance(v, float) and _pd.isna(v)):
                v = ""
            else:
                sv = str(v).strip()
                v = "" if sv.lower() == "nan" or sv == "—" else sv
        elif k == "description":
            if v is None or (isinstance(v, float) and _pd.isna(v)):
                v = ""
            else:
                sv = str(v)
                v = "" if sv.strip().lower() == "nan" else sv
        sanitized[k] = v
    sanitized = {k: v for k, v in sanitized.items()
                 if k not in {"id", "user_id", "created_at", "updated_at"}}
    # T4-001: whitelist guard — invalid subcategory for final category → ''
    if "subcategory" in sanitized:
        category = str(sanitized.get("category", getattr(obj, "category", "") or ""))
        subcategory = str(sanitized.get("subcategory") or "")
        if subcategory and subcategory != "—":
            if subcategory not in known_taxonomy(obj.user_id, session).get(category, ()):
                sanitized["subcategory"] = ""
        elif subcategory == "—":
            sanitized["subcategory"] = ""
    # T4-001 extra: if only category changed, existing sub may now be invalid
    elif "category" in sanitized:
        category = str(sanitized.get("category") or "")
        subcategory = str(getattr(obj, "subcategory", "") or "")
        if subcategory and subcategory not in known_taxonomy(
                obj.user_id, session).get(category, ()):
            sanitized["subcategory"] = ""
    return sanitized


def _update_expense_in_session(session, user_id, expense_id, updates,
                               expected_updated_at=None):
    obj = session.query(Expense).filter(
        Expense.id == expense_id, Expense.user_id == user_id).first()
    if not obj:
        return None, {}, None
    if "trip_id" in updates and updates["trip_id"] is not None:
        if not session.query(Trip.id).filter(
                Trip.id == str(updates["trip_id"]), Trip.user_id == user_id,
                Trip.deleted_at.is_(None)).first():
            raise ValueError("trip does not belong to user")
    feedback = None
    if "category" in updates and str(updates.get("category")) != str(obj.category):
        if obj.suggest_source and obj.suggest_confidence is not None:
            feedback = {
                "expense_id": expense_id, "raw_description": obj.description or "",
                "merchant_canonical": obj.suggest_merchant or "",
                "predicted_category": obj.suggest_category or obj.category,
                "predicted_confidence": obj.suggest_confidence,
                "selected_category": updates.get("category"),
                "model_version": obj.suggest_model_version,
            }
    sanitized = _sanitize_expense_updates(session, obj, updates)
    updated_at = _utcnow()
    if expected_updated_at is None:
        for key, value in sanitized.items():
            if hasattr(obj, key):
                setattr(obj, key, value)
        obj.updated_at = updated_at
        session.flush()
    else:
        values = {key: value for key, value in sanitized.items()
                  if hasattr(obj, key)}
        values["updated_at"] = updated_at
        changed = session.query(Expense).filter(
            Expense.id == expense_id,
            Expense.user_id == user_id,
            Expense.updated_at == expected_updated_at,
        ).update(values, synchronize_session=False)
        if changed != 1:
            raise ExpenseMutationConflict("expense changed during mutation")
        session.expire(obj)
        session.refresh(obj)
    return obj, sanitized, feedback


def update_expense(user_id, expense_id, updates):
    feedback = None
    with get_session() as session:
        obj, sanitized, feedback = _update_expense_in_session(
            session, user_id, expense_id, updates)
        if obj is None:
            return False
        log_audit(session, user_id, "UPDATE", "expenses", expense_id, sanitized)
    if feedback:
        record_ml_feedback(user_id, feedback)
    return True


@_ml_lifecycle
def save_ml_model(user_id, info, training_rows=None):
    """Persist evaluated metadata and the rows the model was trained on;
    assign the next per-user version."""
    from ml.registry import ModelInfo
    from ml.artifacts import validate_artifact_metadata, validate_ml_identity
    removed_artifacts = []
    if not isinstance(info, ModelInfo):
        raise ValueError("an evaluated ModelInfo with metrics is required")
    validate_ml_identity(user_id, info.name, info.version, allow_zero=True)
    if not info.metrics:
        raise ValueError("an evaluated ModelInfo with metrics is required")
    validate_artifact_metadata(info.artifact_path, info.artifact_sha256)
    with get_session() as s:
        latest = s.query(MlModel).filter_by(user_id=user_id, name=info.name).order_by(MlModel.version.desc()).first()
        version = (latest.version + 1) if latest else (info.version or 1)
        # SQLite reuses the id of a discarded last row. Every transition is
        # audited, so this count is above any revision the old row had.
        revision = (latest.revision if latest else
                    s.query(AuditLog).filter_by(user_id=user_id, table_name="ml_models").count())
        if info.artifact_path is not None:
            from ml.artifacts import canonical_artifact_path, load_verified
            expected = canonical_artifact_path(info.artifact_path, user_id, info.name, version)
            load_verified(expected, info.artifact_sha256)
            stored_artifact_path = str(expected)
        else:
            stored_artifact_path = None
        row = MlModel(user_id=user_id, name=info.name, version=version,
                      trained_rows=info.trained_rows, trained_at=info.trained_at,
                      dataset_fingerprint=info.dataset_fingerprint, metrics=dict(info.metrics), active=False,
                      artifact_path=stored_artifact_path, artifact_sha256=info.artifact_sha256,
                      pipeline_version=info.pipeline_version, dataset_revision=info.dataset_revision,
                      promotion_reason=info.promotion_reason, revision=revision,
                      training_rows=training_rows)
        s.add(row)
        s.flush()
        keep = (s.query(MlModel).filter_by(user_id=user_id, name=info.name)
                .filter(MlModel.active.is_(True)).all())
        keep_ids = {r.id for r in keep}
        keep_ids.update(r.id for r in s.query(MlModel).filter_by(user_id=user_id, name=info.name)
                        .order_by(MlModel.version.desc()).limit(4).all())
        for old in (s.query(MlModel).filter_by(user_id=user_id, name=info.name)
                    .filter(or_(MlModel.artifact_path.isnot(None),
                                MlModel.artifact_sha256.isnot(None),
                                MlModel.training_rows.isnot(None))).all()):
            if old.id not in keep_ids:
                if _safe_ml_artifact_path(user_id, old.name, old.version,
                                          old.artifact_path):
                    removed_artifacts.append((user_id, old.name, old.version))
                s.delete(old)
    for owner_id, model_name, model_version in removed_artifacts:
        try:
            from ml.artifacts import remove_artifact
            remove_artifact(owner_id, model_name, model_version)
        except Exception as cleanup_error:
            logger.warning("could not remove retained ML artifact for user %s model %s v%s: %s",
                           owner_id, model_name, model_version, cleanup_error)
    return ModelInfo(info.name, version, info.trained_rows, info.trained_at, info.dataset_fingerprint,
                     dict(info.metrics), stored_artifact_path, info.artifact_sha256,
                     info.pipeline_version, info.dataset_revision, info.promotion_reason,
                     revision)


def get_ml_training_rows(user_id, name, version):
    with get_session() as s:
        return s.query(MlModel.training_rows).filter_by(
            user_id=user_id, name=name, version=version).scalar()


def add_missing_ml_training_rows(user_id, name, version, training_rows):
    """For a version from before the rows were stored."""
    with get_session() as s:
        row = (s.query(MlModel).filter_by(user_id=user_id, name=name, version=version)
               .filter(MlModel.training_rows.is_(None)).first())
        if row:
            row.training_rows = training_rows


def is_ml_dataset_discarded(user_id, name, dataset_fingerprint):
    """Whether the user discarded a version trained on this data (NJO-162).
    The audit entry of the discard is the only record of it."""
    with get_session() as s:
        entries = s.query(AuditLog.details).filter_by(
            user_id=user_id, table_name="ml_models", action="DELETE").filter(
            AuditLog.record_id.startswith(f"{name}:v", autoescape=True)).all()
    return any(json.loads(details).get("dataset_fingerprint") == dataset_fingerprint
               for (details,) in entries)


def list_ml_models(user_id, name=None):
    from ml.registry import ModelInfo
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, name or "model", 1)
    if name is not None:
        validate_ml_identity(user_id, name, 1)
    with get_session() as s:
        q = s.query(MlModel).filter_by(user_id=user_id)
        if name:
            q = q.filter_by(name=name)
        rows = q.order_by(MlModel.name, MlModel.version).all()
    return [_model_info(r) for r in rows]


def _model_info(row):
    from ml.registry import ModelInfo
    return ModelInfo(row.name, row.version, row.trained_rows, row.trained_at,
                     row.dataset_fingerprint, dict(row.metrics or {}),
                     row.artifact_path, row.artifact_sha256, row.pipeline_version,
                     row.dataset_revision, row.promotion_reason, row.revision)


def _check_ml_revision(row, expected_revision):
    """Must run inside the write transaction, under _ml_lifecycle."""
    if expected_revision is not None and row.revision != expected_revision:
        raise MlRevisionConflict(expected_revision, row.revision)


def _safe_ml_artifact_path(user_id, name, version, stored_path):
    """Return only this row's canonical path; tampered DB paths are ignored."""
    if not stored_path:
        return None
    try:
        from ml.artifacts import canonical_artifact_path
        return str(canonical_artifact_path(stored_path, user_id, name, version))
    except (OSError, TypeError, ValueError):
        return None


@_ml_lifecycle
def activate_ml_model(user_id, name, version, promotion_reason=None,
                      expected_revision=None):
    from ml.registry import ModelInfo
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, name, version)
    with get_session() as s:
        row = s.query(MlModel).filter_by(user_id=user_id, name=name, version=version).first()
        if not row or not row.metrics:
            raise KeyError(f"evaluated model {name} v{version} not found")
        _check_ml_revision(row, expected_revision)
        if (row.artifact_path is None) != (row.artifact_sha256 is None):
            raise ValueError("artifact metadata must include both path and sha256")
        if row.artifact_path is not None:
            from ml.artifacts import load_verified
            expected = _safe_ml_artifact_path(user_id, name, version, row.artifact_path)
            if expected is None:
                raise ValueError("artifact path is not canonical for this model")
            load_verified(expected, row.artifact_sha256)
        s.query(MlModel).filter_by(user_id=user_id, name=name).update(
            {"active": False, "revision": MlModel.revision + 1})
        row.active = True
        if promotion_reason is not None:
            row.promotion_reason = promotion_reason
        log_audit(s, user_id, "UPDATE", "ml_models", f"{name}:v{version}",
                  {"action": "activate", "version": version,
                   "revision": row.revision})
        return _model_info(row)


def get_active_ml_model(user_id, name):
    from ml.registry import ModelInfo
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, name, 1)
    with get_session() as s:
        row = s.query(MlModel).filter_by(user_id=user_id, name=name, active=True).first()
    if not row:
        return None
    return _model_info(row)


@_ml_lifecycle
def deactivate_ml_model(user_id, name, version=None, expected_revision=None):
    """ML-01: turn the active model off WITHOUT deleting anything.

    Artifacts and every registered version are kept so reactivation or
    inspection stays possible. Audited; idempotent.

    With ``version``, only that version may be turned off: a missing row is a
    KeyError and another active version is a ValueError."""
    from ml.registry import ModelInfo
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, name, 1)
    with get_session() as s:
        if version is not None:
            row = s.query(MlModel).filter_by(user_id=user_id, name=name, version=version).first()
            if not row:
                raise KeyError(f"model {name} v{version} not found")
            _check_ml_revision(row, expected_revision)
        rows = s.query(MlModel).filter_by(user_id=user_id, name=name, active=True).all()
        if not rows:
            return None
        if version is not None and rows[0].version != version:
            raise ValueError("this model version is not the active one")
        s.query(MlModel).filter_by(user_id=user_id, name=name).update(
            {"revision": MlModel.revision + 1})
        for r in rows:
            r.active = False
        info = _model_info(rows[0])
        log_audit(s, user_id, "UPDATE", "ml_models", f"{name}:v{info.version}",
                  {"action": "deactivate", "was_version": info.version,
                   "revision": info.revision})
        return info


@_ml_lifecycle
def discard_ml_model_version(user_id, name, version, expected_revision=None):
    """ML-01: delete ONE evaluated candidate version (never the active one).

    Discarding a candidate can never touch the active model or history of
    other versions. Returns True when a row was removed."""
    removed_artifact = None
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, name, version)
    with get_session() as s:
        row = s.query(MlModel).filter_by(user_id=user_id, name=name,
                                         version=version).first()
        if not row:
            return False
        _check_ml_revision(row, expected_revision)
        if row.active:
            raise ValueError("cannot discard the active model — deactivate it first")
        s.query(MlModel).filter_by(user_id=user_id, name=name).update(
            {"revision": MlModel.revision + 1})
        if _safe_ml_artifact_path(user_id, name, version, row.artifact_path):
            removed_artifact = (user_id, name, version)
        s.delete(row)
        log_audit(s, user_id, "DELETE", "ml_models", f"{name}:v{version}",
                  {"action": "discard_candidate", "version": version,
                   "revision": row.revision,
                   "dataset_fingerprint": row.dataset_fingerprint,
                   "metrics": dict(row.metrics or {})})
    if removed_artifact:
        try:
            from ml.artifacts import remove_artifact
            remove_artifact(*removed_artifact)
        except Exception as cleanup_error:
            logger.warning("could not discard ML artifact for user %s model %s v%s: %s",
                           removed_artifact[0], removed_artifact[1], removed_artifact[2], cleanup_error)
    return True


def record_ml_feedback(user_id, event_data):
    """Append one immutable ML feedback event."""
    from domain.merchant import normalize_merchant
    desc = str(event_data.get("raw_description") or "")
    row = MlFeedbackEvent(user_id=user_id, expense_id=event_data.get("expense_id"),
        raw_description=desc, merchant_canonical=event_data.get("merchant_canonical") or normalize_merchant(desc),
        predicted_category=event_data.get("predicted_category"), predicted_confidence=event_data.get("predicted_confidence"),
        selected_category=event_data.get("selected_category"),
        suggestion_type=event_data.get("suggestion_type"),
        outcome=event_data.get("outcome"),
        predicted_json=event_data.get("predicted_json"),
        selected_json=event_data.get("selected_json"),
        model_version=event_data.get("model_version"))
    with get_session() as s:
        s.add(row)
    return row.id


def get_ml_feedback(user_id):
    from ml.artifacts import validate_ml_identity
    validate_ml_identity(user_id, "model", 1)
    with get_session() as s:
        rows = s.query(MlFeedbackEvent).filter_by(user_id=user_id).order_by(MlFeedbackEvent.id).all()
    return [{"id": r.id, "expense_id": r.expense_id, "raw_description": r.raw_description,
             "merchant_canonical": r.merchant_canonical, "predicted_category": r.predicted_category,
             "predicted_confidence": r.predicted_confidence, "selected_category": r.selected_category,
             "suggestion_type": r.suggestion_type, "outcome": r.outcome,
             "predicted_json": r.predicted_json, "selected_json": r.selected_json,
             "model_version": r.model_version, "created_at": r.created_at} for r in rows]


def _soft_delete_expense_in_session(session, user_id, expense_id,
                                    expected_updated_at=None):
    obj = session.query(Expense).filter(
        Expense.id == expense_id, Expense.user_id == user_id).first()
    if not obj:
        return None, False
    if obj.is_deleted:
        return obj, False
    deleted_at = _utcnow()
    updated_at = _utcnow()
    if expected_updated_at is None:
        obj.is_deleted = True
        obj.deleted_at = deleted_at
        obj.updated_at = updated_at
        session.flush()
    else:
        changed = session.query(Expense).filter(
            Expense.id == expense_id,
            Expense.user_id == user_id,
            Expense.updated_at == expected_updated_at,
        ).update({"is_deleted": True, "deleted_at": deleted_at,
                  "updated_at": updated_at}, synchronize_session=False)
        if changed != 1:
            raise ExpenseMutationConflict("expense changed during mutation")
        session.expire(obj)
        session.refresh(obj)
    return obj, True


def soft_delete_expense(user_id, expense_id):
    with get_session() as session:
        obj, changed = _soft_delete_expense_in_session(session, user_id, expense_id)
        if obj is None:
            return False
        if changed:
            log_audit(session, user_id, "DELETE", "expenses", expense_id, {"soft": True})
    return True


def _restore_expense_in_session(session, user_id, expense_id,
                                expected_updated_at=None):
    obj = session.query(Expense).filter(
        Expense.id == expense_id, Expense.user_id == user_id).first()
    if not obj:
        return None, False
    if not obj.is_deleted:
        return obj, False
    updated_at = _utcnow()
    if expected_updated_at is None:
        obj.is_deleted = False
        obj.deleted_at = None
        obj.updated_at = updated_at
        session.flush()
    else:
        changed = session.query(Expense).filter(
            Expense.id == expense_id,
            Expense.user_id == user_id,
            Expense.updated_at == expected_updated_at,
        ).update({"is_deleted": False, "deleted_at": None,
                  "updated_at": updated_at}, synchronize_session=False)
        if changed != 1:
            raise ExpenseMutationConflict("expense changed during mutation")
        session.expire(obj)
        session.refresh(obj)
    return obj, True


def restore_expense(user_id, expense_id):
    with get_session() as session:
        obj, changed = _restore_expense_in_session(session, user_id, expense_id)
        if obj is None:
            return False
        if changed:
            log_audit(session, user_id, "RESTORE", "expenses", expense_id, {})
    return True


# ── Income ────────────────────────────────────────────────────────────────────

_INC_COLS = ["id","user_id","date","source","income_type","hours","rate",
             "budgeted","actual","currency","budgeted_eur","actual_eur",
             "notes","settlement_ref","template_id",
             "is_deleted","deleted_at","created_at","updated_at"]

# Legacy installs stored the type inside `source`; map those labels on read.
_LEGACY_INCOME_TYPES = {
    "Primary Salary": "Salary",
    "Freelance / Side Income": "Freelance",
    "Investment Returns": "Investment",
    "Rental Income": "Rental",
}


def _fill_income_types(df: pd.DataFrame) -> pd.DataFrame:
    if not df.empty and "income_type" in df.columns:
        df["income_type"] = (df["income_type"]
                             .fillna(df["source"].map(_LEGACY_INCOME_TYPES))
                             .fillna("Other"))
    return df


def get_income(user_id, include_deleted=False):
    with get_session() as s:
        q = s.query(Income).filter(Income.user_id == user_id)
        if not include_deleted:
            q = q.filter(Income.is_deleted.is_not(True))
        rows = q.order_by(Income.date.desc()).all()
    df = _to_df(rows, _INC_COLS)
    df = _parse_dates(df, ["date", "created_at", "deleted_at"])
    return _fill_income_types(df)


# ── Income templates (#25): recurring-income board ───────────────────────────

_INC_TPL_COLS = ["id", "description", "income_type", "amount", "currency",
                 "amount_eur", "due_day", "start_month", "notes", "active",
                 "sort_order"]

SALARY_TEMPLATE_NAME = "Fixed salary"


def get_income_templates(user_id, include_inactive=True):
    """Board cards ordered by sort_order then description."""
    with get_session() as s:
        q = s.query(IncomeTemplate).filter(
            IncomeTemplate.user_id == user_id)
        if not include_inactive:
            q = q.filter(IncomeTemplate.active.isnot(False))
        rows = (q.order_by(IncomeTemplate.sort_order.asc(),
                           IncomeTemplate.description.asc()).all())
    df = _to_df(rows, _INC_TPL_COLS)
    return df


def add_income_template(user_id, row, session=None):
    tpl_id = str(uuid.uuid4())
    with (nullcontext(session) if session is not None else get_session()) as s:
        s.add(IncomeTemplate(
            id=tpl_id, user_id=user_id,
            description=row.get("description", ""),
            income_type=row.get("income_type", "Other"),
            amount=float(row.get("amount", 0)),
            currency=row.get("currency", "EUR"),
            amount_eur=float(row.get("amount_eur", 0)),
            due_day=row.get("due_day"), start_month=row.get("start_month"),
            notes=row.get("notes", ""),
            active=bool(row.get("active", True)),
            sort_order=int(row.get("sort_order", 0))))
        log_audit(s, user_id, "CREATE", "income_templates", tpl_id,
                  {"description": row.get("description")})
    return tpl_id


def update_income_template(user_id, tpl_id, updates, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = (s.query(IncomeTemplate)
               .filter(IncomeTemplate.id == str(tpl_id),
                       IncomeTemplate.user_id == user_id).first())
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k) and k not in ("id", "user_id"):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "income_templates", str(tpl_id),
                  updates)
    return True


def delete_income_template(user_id, tpl_id, session=None):
    """Hard delete — board cards are user-managed, history is in audit."""
    with (nullcontext(session) if session is not None else get_session()) as s:
        n = (s.query(IncomeTemplate)
             .filter(IncomeTemplate.id == str(tpl_id),
                     IncomeTemplate.user_id == user_id)
             .delete(synchronize_session=False))
        if n:
            log_audit(s, user_id, "DELETE", "income_templates",
                      str(tpl_id), {})
    return bool(n)


# ── Trips (#14): vacation envelopes ──────────────────────────────────────────

_TRIP_COLS = ["id", "name", "destination", "start_date", "end_date",
              "envelope_eur", "envelope_amount", "envelope_currency",
              "envelope_rate", "envelope_rate_at", "dest_currency",
              "participants_json", "checklist_json", "latitude", "longitude",
              "geocoded_at", "archived_at", "created_at", "updated_at",
              "revision"]


def get_trips(user_id):
    """All trips oldest-start first."""
    with get_session() as s:
        rows = (s.query(Trip)
                .filter(Trip.user_id == user_id, Trip.deleted_at.is_(None))
                .order_by(Trip.start_date.asc().nulls_last(),
                          Trip.created_at.asc()).all())
    return _to_df(rows, _TRIP_COLS)


def add_trip(user_id, row):
    trip_id = str(uuid.uuid4())
    with get_session() as s:
        s.add(Trip(
            id=trip_id, user_id=user_id,
            name=row.get("name", "Trip"),
            destination=row.get("destination", ""),
            start_date=row.get("start_date"),
            end_date=row.get("end_date"),
            envelope_eur=float(row.get("envelope_eur", 0)),
            envelope_amount=row.get("envelope_amount"),
            envelope_currency=row.get("envelope_currency"),
            envelope_rate=row.get("envelope_rate"),
            envelope_rate_at=row.get("envelope_rate_at"),
            dest_currency=row.get("dest_currency", "EUR"),
            latitude=row.get("latitude"), longitude=row.get("longitude"),
            geocoded_at=row.get("geocoded_at"), archived_at=row.get("archived_at"),
            participants_json=row.get("participants_json") or [],
            checklist_json=row.get("checklist_json") or [], revision=1))
        log_audit(s, user_id, "CREATE", "trips", trip_id,
                  {"name": row.get("name")})
    return trip_id


class StaleTripError(Exception):
    """The trip changed after the caller read it."""


def _check_trip_revision(trip, expected):
    if expected is not None and str(int(trip.revision or 0)) != expected:
        raise StaleTripError()


def update_trip(user_id, trip_id, updates, expected_revision=None):
    with get_session() as s:
        obj = (s.query(Trip).filter(Trip.id == str(trip_id),
                                    Trip.user_id == user_id).first())
        if not obj:
            return False
        _check_trip_revision(obj, expected_revision)
        for k, v in updates.items():
            if hasattr(obj, k) and k not in ("id", "user_id", "revision",
                                             "created_at", "updated_at",
                                             "deleted_at"):
                setattr(obj, k, v)
        obj.revision = int(obj.revision or 0) + 1
        obj.updated_at = _utcnow()
        log_audit(s, user_id, "UPDATE", "trips", str(trip_id), updates)
    return True


def delete_trip(user_id, trip_id, expected_revision=None):
    with get_session() as s:
        obj = s.query(Trip).filter(Trip.id == str(trip_id),
                                   Trip.user_id == user_id).first()
        if obj and obj.deleted_at is None:
            _check_trip_revision(obj, expected_revision)
            now = _utcnow()
            obj.deleted_at = now
            obj.updated_at = now
            obj.revision = int(obj.revision or 0) + 1
            s.query(Expense).filter(Expense.user_id == user_id,
                                    Expense.trip_id == str(trip_id)).update(
                {Expense.trip_id: None, Expense.updated_at: now},
                synchronize_session=False)
            log_audit(s, user_id, "DELETE", "trips", str(trip_id), {})
            return True
    return False


def sync_salary_income_template(user_id, session=None):
    """#25: keep the 'Fixed salary' board card in lockstep with
    UserSettings.salary_* (the source of truth). Creates it when salary is
    active and missing, updates it on raises, deactivates it when salary is
    switched off. Idempotent; safe to call on every page load."""
    st = get_settings(user_id, session=session) or {}
    active = bool(st.get("salary_active", False))
    amount = float(st.get("salary_amount") or 0.0)
    currency = str(st.get("salary_currency") or "EUR")
    from utils import get_rates, to_eur
    amount_eur = to_eur(amount, currency, get_rates(st))
    day = int(st.get("salary_day") or 1)
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = (s.query(IncomeTemplate)
               .filter(IncomeTemplate.user_id == user_id,
                       IncomeTemplate.description == SALARY_TEMPLATE_NAME)
               .first())
        if obj is None:
            if not active:
                return False
            s.add(IncomeTemplate(
                user_id=user_id, description=SALARY_TEMPLATE_NAME,
                income_type="Salary", amount=amount, currency=currency,
                amount_eur=amount_eur,
                due_day=day, active=True, sort_order=-1000,
                notes="Synced from My fixed salary"))
            log_audit(s, user_id, "CREATE", "income_templates",
                      SALARY_TEMPLATE_NAME, {"sync": True})
            return True
        changed = False
        want_active = active
        if bool(obj.active) != want_active:
            obj.active = want_active
            changed = True
        if active:
            for attr, val in (("income_type", "Salary"), ("amount", amount),
                              ("currency", currency), ("amount_eur", amount_eur),
                              ("due_day", day)):
                if getattr(obj, attr) != val:
                    setattr(obj, attr, val)
                    changed = True
        if changed:
            log_audit(s, user_id, "UPDATE", "income_templates",
                      str(obj.id), {"sync_from_salary": True})
    return True


def add_income(user_id, row, session=None):
    inc_id = str(uuid.uuid4())
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = Income(
            id=inc_id, user_id=user_id,
            date=row.get("date"), source=row.get("source",""),
            income_type=row.get("income_type","Other"),
            hours=row.get("hours"), rate=row.get("rate"),
            budgeted=float(row.get("budgeted",0)), actual=float(row.get("actual",0)),
            currency=row.get("currency","EUR"),
            budgeted_eur=float(row.get("budgeted_eur",0)),
            actual_eur=float(row.get("actual_eur",0)),
            notes=row.get("notes",""),
            settlement_ref=row.get("settlement_ref"),
            template_id=row.get("template_id"),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "income", inc_id, row)
    return inc_id


def update_income(user_id, income_id, updates, session=None):
    """Edit an income entry. The row stores its own original values — edits
    rewrite this row only, never any other history."""
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = s.query(Income).filter(Income.id == income_id,
                                     Income.user_id == user_id).first()
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "income", income_id, updates)
    return True


def soft_delete_income(user_id, income_id, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = s.query(Income).filter(Income.id == income_id, Income.user_id == user_id).first()
        if not obj:
            return False
        obj.is_deleted = True
        obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "income", income_id, {"soft": True})
    return True


def restore_income(user_id, income_id, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = s.query(Income).filter(Income.id == income_id, Income.user_id == user_id).first()
        if not obj:
            return False
        obj.is_deleted = False
        obj.deleted_at = None
        log_audit(s, user_id, "RESTORE", "income", income_id, {})
    return True


# ── Savings ───────────────────────────────────────────────────────────────────

_SAV_COLS = ["id","user_id","date","goal_name","target_eur","deposited","currency",
             "deposited_eur","interest_rate","balance_eur","notes",
             "accrual_key","settlement_ref",
             "is_deleted","deleted_at","created_at","updated_at"]

def get_savings(user_id, include_deleted=False):
    with get_session() as s:
        q = s.query(Savings).filter(Savings.user_id == user_id)
        if not include_deleted:
            q = q.filter(Savings.is_deleted.is_not(True))
        # A stable order: the balance of a goal is read from its last entry.
        rows = q.order_by(Savings.date.asc(), Savings.created_at.asc()).all()
    df = _to_df(rows, _SAV_COLS)
    df = _parse_dates(df, ["date", "created_at", "deleted_at"])
    return _recompute_savings_balances(df, asof=date.today())


def _recompute_savings_balances(df: pd.DataFrame, asof: date | None = None) -> pd.DataFrame:
    """Rebuild each goal's POSTED balance chain from its deposit history.

    FIN-04 semantics (locked model — intentionally replaces the old chain
    that compounded interest monthly between deposits and tail-accrued the
    last entry into the balance):

    * ``balance_eur`` is the cumulative sum of a goal's deposits in date
      order (posted principal). Unrealized interest is NEVER compounded
      into ``balance_eur``.
    * Unposted accrual (daily ACT/365 on the posted balance, final segment
      including `asof`, minus already-posted credit rows) is exposed as a
      separate display-only column ``pending_interest_eur``, carried by
      every row of the goal so column sums never double-count.
    * No clamps: negative histories stay verbatim. Overdrafts are prevented
      by services.commands validation, not read masking.

    Signature stays backward compatible; DataFrame gains one column.
    """
    import finance as fin
    df = df.copy()
    if "pending_interest_eur" not in df.columns:
        df["pending_interest_eur"] = 0.0
    if df.empty:
        return df
    for goal in df["goal_name"].fillna("").unique():
        rows = df[df["goal_name"].fillna("") == goal].sort_values(
            "date", kind="stable", na_position="first")
        deps = pd.to_numeric(rows["deposited_eur"], errors="coerce").fillna(0.0)
        df.loc[rows.index, "balance_eur"] = deps.cumsum().round(2).values
        pending_total = 0.0
        if asof is not None:
            timeline_rows = [{"date": r["date"],
                              "deposited_eur": r["deposited_eur"],
                              "interest_rate": r["interest_rate"]}
                             for _, r in rows.iterrows()]
            accrued = Decimal(str(fin.goal_balance_timeline(
                timeline_rows, asof=asof)["accrued_interest_eur"]))
            posted_mask = rows["accrual_key"].notna() if "accrual_key" in rows.columns \
                else pd.Series(False, index=rows.index)
            posted = Decimal(str(round(float(
                pd.to_numeric(rows.loc[posted_mask, "deposited_eur"],
                              errors="coerce").fillna(0.0).sum()), 2)))
            pending_total = float(max(accrued - posted, Decimal("0")))
        df.loc[rows.index, "pending_interest_eur"] = round(pending_total, 2)
    return df


def add_savings(user_id, row):
    sav_id = str(uuid.uuid4())
    with get_session() as s:
        obj = Savings(
            id=sav_id, user_id=user_id,
            date=row.get("date"), goal_name=row.get("goal_name",""),
            target_eur=float(row.get("target_eur",0)),
            deposited=float(row.get("deposited",0)),
            currency=row.get("currency","EUR"),
            deposited_eur=float(row.get("deposited_eur",0)),
            interest_rate=float(row.get("interest_rate",0)),
            balance_eur=float(row.get("balance_eur",0)),
            notes=row.get("notes","")
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "savings", sav_id, row)
    return sav_id


def update_savings(user_id, savings_id, updates):
    """Edit a savings entry (date, deposited, target, interest, notes, ...).

    Note: balances are a derived chain recomputed from ALL entries on read,
    so editing an entry intentionally updates the chain from that entry
    forward — no other rows are rewritten."""
    with get_session() as s:
        obj = s.query(Savings).filter(Savings.id == savings_id,
                                      Savings.user_id == user_id).first()
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "savings", savings_id, updates)
    return True


def soft_delete_savings(user_id, savings_id):
    with get_session() as s:
        obj = s.query(Savings).filter(Savings.id == savings_id, Savings.user_id == user_id).first()
        if not obj:
            return False
        obj.is_deleted = True
        obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "savings", savings_id, {"soft": True})
    return True


def restore_savings(user_id, savings_id):
    with get_session() as s:
        obj = s.query(Savings).filter(Savings.id == savings_id, Savings.user_id == user_id).first()
        if not obj:
            return False
        obj.is_deleted = False
        obj.deleted_at = None
        log_audit(s, user_id, "RESTORE", "savings", savings_id, {})
    return True


# ── Savings goal helpers (goal-wide edits) ────────────────────────────────────

def rename_savings_goal(user_id, old_name, new_name, check=None):
    """Rename a goal across its entries AND its term-deposit accounts.

    Returns the number of rows renamed, or 0 when the new name is empty,
    unchanged, or already taken by another goal (renaming into an existing
    goal would silently merge the two histories). ``check(session)`` runs
    first in the transaction and may raise.
    """
    from sqlalchemy import func as _func
    new_name = (new_name or "").strip()
    if not new_name or new_name == old_name:
        return 0
    with get_session() as s:
        if check is not None:
            check(s)
        clash = (s.query(Savings)
                 .filter(Savings.user_id == user_id,
                         Savings.goal_name != old_name,
                         Savings.is_deleted.is_not(True),
                         _func.lower(Savings.goal_name) == new_name.lower())
                 .first())
        if clash is None:
            clash = (s.query(SavingsAccount)
                     .filter(SavingsAccount.user_id == user_id,
                             SavingsAccount.goal_name != old_name,
                             SavingsAccount.is_deleted.is_not(True),
                             _func.lower(SavingsAccount.goal_name) == new_name.lower())
                     .first())
        if clash is not None:
            log_audit(s, user_id, "RENAME", "savings_goal",
                      old_name, {"blocked": new_name, "reason": "name taken"})
            return 0
        n = 0
        for model in (Savings, SavingsAccount):
            for obj in (s.query(model)
                        .filter(model.user_id == user_id,
                                model.goal_name == old_name).all()):
                obj.goal_name = new_name
                n += 1
        log_audit(s, user_id, "RENAME", "savings_goal",
                  old_name, {"new_name": new_name, "rows": n})
    return n


def update_savings_goal(user_id, goal_name, updates):
    """Apply goal-wide values (e.g. target_eur, interest_rate) to every
    active entry of a goal. Balances are a derived chain recomputed on read,
    so editing an entry intentionally updates the chain forward."""
    with get_session() as s:
        rows = (s.query(Savings)
                .filter(Savings.user_id == user_id,
                        Savings.goal_name == goal_name,
                        Savings.is_deleted.is_not(True)).all())
        for obj in rows:
            for k, v in updates.items():
                if hasattr(obj, k):
                    setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "savings_goal", goal_name,
                  {**updates, "rows": len(rows)})
        return len(rows)


def soft_delete_savings_goal(user_id, goal_name):
    """Move every entry of a goal to the trash and remove its term accounts."""
    with get_session() as s:
        n = 0
        rows = (s.query(Savings)
                .filter(Savings.user_id == user_id,
                        Savings.goal_name == goal_name,
                        Savings.is_deleted.is_not(True)).all())
        for obj in rows:
            obj.is_deleted = True
            obj.deleted_at = _utcnow()
            n += 1
        accs = (s.query(SavingsAccount)
                .filter(SavingsAccount.user_id == user_id,
                        SavingsAccount.goal_name == goal_name,
                        SavingsAccount.is_deleted.is_not(True)).all())
        for obj in accs:
            obj.is_deleted = True
            obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "savings_goal", goal_name,
                  {"entries_trashed": n, "accounts_removed": len(accs)})
        return n


# ── Term-deposit accounts (under a savings goal) ──────────────────────────────

_SAV_ACC_COLS = ["id","user_id","goal_name","name","amount","currency",
                 "amount_eur","annual_rate","early_annual_rate","start_date",
                 "maturity_date","status","notes","is_deleted","deleted_at",
                 "created_at","updated_at"]


def get_savings_accounts(user_id, include_deleted=False):
    with get_session() as s:
        q = s.query(SavingsAccount).filter(SavingsAccount.user_id == user_id)
        if not include_deleted:
            q = q.filter(SavingsAccount.is_deleted.is_not(True))
        rows = (q.order_by(SavingsAccount.maturity_date.asc().nullslast(),
                           SavingsAccount.created_at.asc()).all())
    df = _to_df(rows, _SAV_ACC_COLS)
    return _parse_dates(df, ["start_date", "maturity_date", "created_at", "deleted_at"])


def add_savings_account(user_id, row):
    acc_id = str(uuid.uuid4())
    with get_session() as s:
        obj = SavingsAccount(
            id=acc_id, user_id=user_id,
            goal_name=row.get("goal_name", ""), name=row.get("name", ""),
            amount=float(row.get("amount", 0)), currency=row.get("currency", "EUR"),
            amount_eur=float(row.get("amount_eur", 0)),
            annual_rate=float(row.get("annual_rate", 0)),
            early_annual_rate=(None if row.get("early_annual_rate") is None
                               else float(row["early_annual_rate"])),
            start_date=row.get("start_date"), maturity_date=row.get("maturity_date"),
            status=row.get("status", "active"), notes=row.get("notes", ""),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "savings_accounts", acc_id, row)
    return acc_id


def update_savings_account(user_id, acc_id, updates):
    with get_session() as s:
        obj = (s.query(SavingsAccount)
               .filter(SavingsAccount.id == acc_id,
                       SavingsAccount.user_id == user_id).first())
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "savings_accounts", acc_id, updates)
    return True


def soft_delete_savings_account(user_id, acc_id):
    with get_session() as s:
        obj = (s.query(SavingsAccount)
               .filter(SavingsAccount.id == acc_id,
                       SavingsAccount.user_id == user_id).first())
        if not obj:
            return False
        obj.is_deleted = True
        obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "savings_accounts", acc_id, {"soft": True})
    return True


def restore_savings_account(user_id, acc_id):
    with get_session() as s:
        obj = (s.query(SavingsAccount)
               .filter(SavingsAccount.id == acc_id,
                       SavingsAccount.user_id == user_id).first())
        if not obj:
            return False
        obj.is_deleted = False
        obj.deleted_at = None
        log_audit(s, user_id, "RESTORE", "savings_accounts", acc_id, {})
    return True


# ── Budgets ───────────────────────────────────────────────────────────────────

_BUD_COLS = ["id","user_id","year","month","category","subcategory","budgeted_eur"]

def get_budgets(user_id):
    with get_session() as s:
        rows = s.query(Budget).filter(Budget.user_id == user_id).all()
    return _to_df(rows, _BUD_COLS)


# ── User taxonomy (#16): per-user category/subcategory registry ───────────────

TAXONOMY_RESERVED_CATEGORY = "Uncategorized"
_TAXONOMY_COLS = ["id", "user_id", "category", "subcategory",
                  "sort_order", "is_deleted", "created_at"]


def ensure_user_taxonomy_seeded(user_id):
    """Seed the user's registry from domain/taxonomy.CATEGORIES on first
    access. Idempotent: a second call is a no-op. 'Uncategorized' is seeded
    last and treated as reserved by every mutation below."""
    from domain.taxonomy import CATEGORIES as _SEED

    with get_session() as s:
        if (s.query(UserTaxonomy)
             .filter(UserTaxonomy.user_id == user_id).first()):
            return False
        order = 0
        for cat, subs in _SEED.items():
            pairs = [(cat, sub) for sub in subs] or [(cat, "")]
            for cat_, sub in pairs:
                s.add(UserTaxonomy(user_id=user_id, category=cat_,
                                   subcategory=sub, sort_order=order))
                order += 1
        s.add(UserTaxonomy(user_id=user_id,
                           category=TAXONOMY_RESERVED_CATEGORY,
                           subcategory="", sort_order=order))
        log_audit(s, user_id, "CREATE", "user_taxonomy", user_id,
                  {"seed": True})
        try:
            # Flush inside the session so the (user_id, category, subcategory)
            # unique constraint arbitrates a concurrent first-seed here: two
            # mutations racing on a fresh user both pass the empty check
            # above before either commits (S2 concurrent add_expense).
            s.flush()
        except IntegrityError:
            # The other writer's committed seed wins; treat as the no-op
            # path. If no rows exist after rollback this is a real failure.
            s.rollback()
            if not (s.query(UserTaxonomy)
                     .filter(UserTaxonomy.user_id == user_id).first()):
                raise
            return False
    return True


def get_user_taxonomy(user_id, include_deleted=False):
    """Full registry as a DataFrame; deleted rows hidden unless asked."""
    with get_session() as s:
        q = s.query(UserTaxonomy).filter(UserTaxonomy.user_id == user_id)
        if not include_deleted:
            q = q.filter(UserTaxonomy.is_deleted.is_not(True))
        rows = (q.order_by(UserTaxonomy.sort_order.asc(),
                           UserTaxonomy.id.asc()).all())
    df = _to_df(rows, _TAXONOMY_COLS)
    return _parse_dates(df, ["created_at"])


def upsert_user_category(user_id, category, subcategories, sort_order=0, session=None):
    """Create a category or replace its whole subcategory set. Reserved and
    empty names are refused; returns the category name."""
    cat = str(category or "").strip()
    if not cat:
        raise ValueError("category name must not be empty")
    if cat == TAXONOMY_RESERVED_CATEGORY:
        raise ValueError(f"{TAXONOMY_RESERVED_CATEGORY!r} is reserved")
    subs = [str(x or "").strip() for x in (subcategories or [])]
    subs = [x for x in subs if x] or [""]
    with (nullcontext(session) if session is not None else get_session()) as s:
        existing = (s.query(UserTaxonomy)
                    .filter(UserTaxonomy.user_id == user_id,
                            UserTaxonomy.category == cat).all())
        action = "UPDATE" if existing else "CREATE"
        keep = set(subs)
        for obj in existing:
            if obj.subcategory not in keep:
                s.delete(obj)
        have = {obj.subcategory for obj in existing}
        for i, sub in enumerate(subs):
            if sub in have:
                (s.query(UserTaxonomy)
                 .filter(UserTaxonomy.user_id == user_id,
                         UserTaxonomy.category == cat,
                         UserTaxonomy.subcategory == sub)
                 .update({"sort_order": sort_order + i, "is_deleted": False},
                         synchronize_session=False))
            else:
                s.add(UserTaxonomy(user_id=user_id, category=cat,
                                   subcategory=sub,
                                   sort_order=sort_order + i))
        log_audit(s, user_id, action, "user_taxonomy", cat,
                  {"subcategories": subs, "sort_order": sort_order})
    return cat


def _bulk_remap_category(s, user_id, old, new):
    """Move expenses, recurring templates, budgets and planned purchases from
    one category to another inside an open session; audits each touched
    table."""
    n_exp = (s.query(Expense)
             .filter(Expense.user_id == user_id, Expense.category == old)
             .update({"category": new}, synchronize_session=False))
    n_rec = (s.query(Recurring)
             .filter(Recurring.user_id == user_id, Recurring.category == old)
             .update({"category": new}, synchronize_session=False))
    n_bud = (s.query(Budget)
             .filter(Budget.user_id == user_id, Budget.category == old)
             .update({"category": new}, synchronize_session=False))
    n_buy = (s.query(BigPurchase)
             .filter(BigPurchase.user_id == user_id,
                     BigPurchase.category == old)
             .update({"category": new}, synchronize_session=False))
    # The fun and travel pools name categories too. Without this, their totals
    # would silently lose the renamed category.
    from domain.money import DEFAULT_FUN_CATEGORIES, DEFAULT_TRAVEL_CATEGORIES
    settings = get_settings(user_id, session=s)
    pools = {}
    for key, default in (("fun_categories", DEFAULT_FUN_CATEGORIES),
                         ("travel_categories", DEFAULT_TRAVEL_CATEGORIES)):
        pool = [str(entry) for entry in settings.get(key) or default]
        moved = [new + entry[len(old):]
                 if entry == old or entry.startswith(f"{old} \u203a ") else entry
                 for entry in pool]
        if moved != pool:
            pools[key] = list(dict.fromkeys(moved))
    if pools:
        save_settings(user_id, pools, session=s)
    if n_exp:
        log_audit(s, user_id, "UPDATE", "expenses", f"remap:{old}->{new}",
                  {"rows": int(n_exp)})
    if n_rec:
        log_audit(s, user_id, "UPDATE", "recurring", f"remap:{old}->{new}",
                  {"rows": int(n_rec)})
    if n_bud:
        log_audit(s, user_id, "UPDATE", "budgets", f"remap:{old}->{new}",
                  {"rows": int(n_bud)})
    if n_buy:
        log_audit(s, user_id, "UPDATE", "big_purchases", f"remap:{old}->{new}",
                  {"rows": int(n_buy)})
    return int(n_exp) + int(n_rec) + int(n_bud) + int(n_buy)


def rename_user_category(user_id, old, new, session=None):
    """Rename a category everywhere (registry + expenses + recurring +
    budgets + planned purchases) atomically. The reserved name can be neither source nor target;
    renaming onto an existing different category is refused — remap instead."""
    old_c, new_c = str(old or "").strip(), str(new or "").strip()
    if not old_c or not new_c:
        raise ValueError("category names must not be empty")
    if old_c == TAXONOMY_RESERVED_CATEGORY:
        raise ValueError(f"{TAXONOMY_RESERVED_CATEGORY!r} cannot be renamed")
    if new_c == TAXONOMY_RESERVED_CATEGORY:
        raise ValueError(f"cannot rename onto {TAXONOMY_RESERVED_CATEGORY!r}")
    with (nullcontext(session) if session is not None else get_session()) as s:
        clash = (s.query(UserTaxonomy)
                 .filter(UserTaxonomy.user_id == user_id,
                         UserTaxonomy.category == new_c,
                         UserTaxonomy.is_deleted.is_not(True)).first())
        if clash:
            raise ValueError(f"{new_c!r} already exists — use remap instead")
        # Hidden rows of an earlier category with this name would break the
        # unique (category, subcategory) pair.
        (s.query(UserTaxonomy)
         .filter(UserTaxonomy.user_id == user_id,
                 UserTaxonomy.category == new_c)
         .delete(synchronize_session=False))
        moved = _bulk_remap_category(s, user_id, old_c, new_c)
        (s.query(UserTaxonomy)
         .filter(UserTaxonomy.user_id == user_id,
                 UserTaxonomy.category == old_c)
         .update({"category": new_c}, synchronize_session=False))
        log_audit(s, user_id, "UPDATE", "user_taxonomy", new_c,
                  {"renamed_from": old_c, "moved_rows": moved})
    return new_c


def soft_delete_user_category(user_id, category, session=None):
    """Hide a category from pickers/effective lists without touching data."""
    cat = str(category or "").strip()
    if cat == TAXONOMY_RESERVED_CATEGORY:
        raise ValueError(f"{TAXONOMY_RESERVED_CATEGORY!r} cannot be deleted")
    with (nullcontext(session) if session is not None else get_session()) as s:
        n = (s.query(UserTaxonomy)
             .filter(UserTaxonomy.user_id == user_id,
                     UserTaxonomy.category == cat,
                     UserTaxonomy.is_deleted.is_not(True))
             .update({"is_deleted": True}, synchronize_session=False))
        if n:
            log_audit(s, user_id, "DELETE", "user_taxonomy", cat,
                      {"soft": True})
    return bool(n)


def remap_user_category(user_id, old, new, session=None):
    """Force-move every expense/recurring/budget/planned purchase row from one
    category to another, then drop the source's registry rows entirely. Intended for the
    delete-with-usage flow after can_delete reports usage."""
    old_c, new_c = str(old or "").strip(), str(new or "").strip()
    if not old_c or not new_c or old_c == new_c:
        raise ValueError("remap needs two distinct non-empty categories")
    if old_c == TAXONOMY_RESERVED_CATEGORY:
        raise ValueError(f"cannot move out of {TAXONOMY_RESERVED_CATEGORY!r}")
    with (nullcontext(session) if session is not None else get_session()) as s:
        if session is None:
            ensure_user_taxonomy_seeded(user_id)
        has_target = (s.query(UserTaxonomy)
                      .filter(UserTaxonomy.user_id == user_id,
                              UserTaxonomy.category == new_c).first())
        if not has_target:
            max_order = (s.query(func.max(UserTaxonomy.sort_order))
                         .filter(UserTaxonomy.user_id == user_id).scalar())
            s.add(UserTaxonomy(user_id=user_id, category=new_c,
                               subcategory="",
                               sort_order=(max_order or 0) + 1))
        moved = _bulk_remap_category(s, user_id, old_c, new_c)
        n_gone = (s.query(UserTaxonomy)
                  .filter(UserTaxonomy.user_id == user_id,
                          UserTaxonomy.category == old_c)
                  .delete(synchronize_session=False))
        log_audit(s, user_id, "DELETE", "user_taxonomy", old_c,
                  {"remapped_to": new_c, "moved_rows": moved,
                   "registry_rows_removed": int(n_gone)})
    return moved


def effective_taxonomy(user_id):
    """Live registry as (categories_list, categories_dict) in the same shape
    as domain/taxonomy.CAT_LIST / CATEGORIES, honoring user edits. A
    category's subcategory="" row is a no-subcats marker and is ignored when
    real subcategories exist. Uncached — callers on hot paths should wrap it
    (queries.effective_categories does)."""
    df = get_user_taxonomy(user_id)
    if df.empty:
        ensure_user_taxonomy_seeded(user_id)
        df = get_user_taxonomy(user_id)
    cats: dict[str, list[str]] = {}
    order: dict[str, int] = {}
    for _, r in df.iterrows():
        cat = str(r["category"])
        sub = str(r["subcategory"] or "")
        order.setdefault(cat, int(r["sort_order"]))
        bucket = cats.setdefault(cat, [])
        if sub:
            bucket.append(sub)
    # drop the "" marker for categories that also carry real subcategories
    return ([c for c, _ in sorted(order.items(), key=lambda kv: kv[1])],
            {c: subs for c, subs in cats.items()})


def known_taxonomy(user_id, session=None) -> dict[str, set[str]]:
    """Every category that a row of this user may have, with its subcategories:
    the built-in ones and the user's own. It never seeds the registry, so it is
    safe inside a write transaction."""
    from domain.taxonomy import CATEGORIES
    known = {cat: set(subs) for cat, subs in CATEGORIES.items()}
    known[TAXONOMY_RESERVED_CATEGORY] = set()
    with (nullcontext(session) if session is not None else get_session()) as s:
        for cat, sub in (s.query(UserTaxonomy.category, UserTaxonomy.subcategory)
                         .filter(UserTaxonomy.user_id == user_id,
                                 UserTaxonomy.is_deleted.is_not(True))):
            known.setdefault(cat, set()).update({sub} - {""})
    return known


def reorder_user_categories(user_id, ordered_names, session=None):
    """#16 Settings UI: assign category-level order. Rows keep their
    intra-category subcategory order; each category gets a 1000-wide band so
    single-row sort_orders stay stable in between."""
    with (nullcontext(session) if session is not None else get_session()) as s:
        for idx, cat in enumerate(ordered_names):
            rows = (s.query(UserTaxonomy)
                    .filter(UserTaxonomy.user_id == user_id,
                            UserTaxonomy.category == str(cat))
                    .order_by(UserTaxonomy.sort_order.asc(),
                              UserTaxonomy.id.asc()).all())
            for off, r in enumerate(rows):
                r.sort_order = idx * 1000 + off
        log_audit(s, user_id, "UPDATE", "user_taxonomy", "reorder",
                  {"order": [str(c) for c in ordered_names]})
    return True


def can_delete_user_category(user_id, category, session=None):
    """Usage census for the delete dialog: counts across expenses, recurring
    templates, budgets and planned purchases. deletable=False only for the reserved category."""
    cat = str(category or "").strip()
    with (nullcontext(session) if session is not None else get_session()) as s:
        n_exp = (s.query(Expense)
                 .filter(Expense.user_id == user_id, Expense.category == cat)
                 .count())
        n_rec = (s.query(Recurring)
                 .filter(Recurring.user_id == user_id,
                         Recurring.category == cat).count())
        n_bud = (s.query(Budget)
                 .filter(Budget.user_id == user_id, Budget.category == cat)
                 .count())
        n_buy = (s.query(BigPurchase)
                 .filter(BigPurchase.user_id == user_id,
                         BigPurchase.category == cat).count())
    return {"deletable": cat != TAXONOMY_RESERVED_CATEGORY,
            "expense_count": int(n_exp),
            "recurring_count": int(n_rec),
            "budget_count": int(n_bud),
            "purchase_count": int(n_buy)}


def add_budget(user_id, row, session=None):
    """Upsert a budget row: one row per (user, year, month, category,
    subcategory) scope — saving the same scope again updates it instead of
    creating a duplicate that would be double-counted."""
    year = int(row.get("year", date.today().year))
    month = int(row.get("month", date.today().month))
    category = row.get("category", "") or ""
    subcategory = row.get("subcategory", "") or ""
    value = float(row.get("budgeted_eur", 0))
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = (s.query(Budget)
               .filter(Budget.user_id == user_id, Budget.year == year,
                       Budget.month == month, Budget.category == category,
                       Budget.subcategory == subcategory)
               .first())
        if obj:
            obj.budgeted_eur = value
            log_audit(s, user_id, "UPDATE", "budgets", obj.id, row)
            s.flush()
            return obj.id
        try:
            obj = Budget(
                user_id=user_id, year=year, month=month,
                category=category, subcategory=subcategory,
                budgeted_eur=value
            )
            s.add(obj)
            log_audit(s, user_id, "CREATE", "budgets", "new", row)
            s.flush()
        except Exception:
            if session is not None:
                raise  # The caller owns the transaction and rolls it back.
            s.rollback()
            # Race: another writer inserted same scope — update it instead.
            obj = (s.query(Budget)
                   .filter(Budget.user_id == user_id, Budget.year == year,
                           Budget.month == month, Budget.category == category,
                           Budget.subcategory == subcategory)
                   .first())
            if obj:
                obj.budgeted_eur = value
                log_audit(s, user_id, "UPDATE", "budgets", obj.id, row)
                s.flush()
                return obj.id
            raise
        return obj.id


def delete_budget(user_id, budget_id, check=None):
    with get_session() as s:
        if check is not None:
            check(s)
        obj = s.query(Budget).filter(Budget.id == budget_id, Budget.user_id == user_id).first()
        if not obj:
            return False
        s.delete(obj)
        log_audit(s, user_id, "DELETE", "budgets", budget_id, {})
    return True


# ── Recurring ─────────────────────────────────────────────────────────────────

_REC_COLS = ["id","user_id","category","subcategory","description",
             "amount","currency","amount_eur","due_day","start_month","notes","active",
             "sort_order","is_deleted","deleted_at"]

def get_recurring(user_id):
    with get_session() as s:
        rows = (s.query(Recurring)
                .filter(Recurring.user_id == user_id,
                        Recurring.is_deleted.isnot(True))
                .order_by(Recurring.category.asc(), Recurring.sort_order.asc(),
                          Recurring.description.asc()).all())
    return _to_df(rows, _REC_COLS)


def add_recurring(user_id, row):
    rec_id = str(uuid.uuid4())
    with get_session() as s:
        obj = Recurring(
            id=rec_id, user_id=user_id,
            category=row.get("category",""), subcategory=row.get("subcategory",""),
            description=row.get("description",""),
            amount=float(row.get("amount",0)), currency=row.get("currency","EUR"),
            amount_eur=float(row.get("amount_eur",0)),
            due_day=row.get("due_day"),
            start_month=row.get("start_month"),
            notes=row.get("notes",""), active=bool(row.get("active",True)),
            sort_order=int(row.get("sort_order", 0) or 0),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "recurring", rec_id, row)
    return rec_id


def update_recurring(user_id, rec_id, updates):
    with get_session() as s:
        obj = s.query(Recurring).filter(Recurring.id == rec_id, Recurring.user_id == user_id).first()
        if not obj:
            return False
        if "category" in updates and "subcategory" not in updates:
            if obj.subcategory not in known_taxonomy(user_id, s).get(updates["category"], ()):
                updates = dict(updates, subcategory="")
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "recurring", rec_id, updates)
    return True


# ── Big purchases ─────────────────────────────────────────────────────────────

_BIG_COLS = ["id","user_id","name","category","price","currency","price_eur",
             "usage_hours","importance","status","sort_order","notes",
             "funding_source","funding_goal_ref","expense_id","pre_buy_status",
             "created_at"]

BIG_STATUSES = ["wishlist", "saving", "bought"]


def get_big_purchases(user_id):
    with get_session() as s:
        rows = (s.query(BigPurchase)
                .filter(BigPurchase.user_id == user_id)
                .order_by(BigPurchase.category.asc(), BigPurchase.sort_order.asc(),
                          BigPurchase.created_at.asc(), BigPurchase.name.asc()).all())
    df = _to_df(rows, _BIG_COLS)
    return _parse_dates(df, ["created_at"])


def add_big_purchase(user_id, row):
    bp_id = str(uuid.uuid4())
    with get_session() as s:
        obj = BigPurchase(
            id=bp_id, user_id=user_id,
            name=row.get("name",""), category=row.get("category","Other"),
            price=float(row.get("price",0)), currency=row.get("currency","EUR"),
            price_eur=float(row.get("price_eur",0)),
            usage_hours=float(row.get("usage_hours",0)),
            importance=int(row.get("importance",3)),
            status=row.get("status","wishlist"),
            sort_order=int(row.get("sort_order", 0) or 0),
            notes=row.get("notes",""),
            funding_source=row.get("funding_source"),
            funding_goal_ref=row.get("funding_goal_ref"),
            expense_id=row.get("expense_id"),
            pre_buy_status=row.get("pre_buy_status"),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "big_purchases", bp_id, row)
    return bp_id


def update_big_purchase(user_id, bp_id, updates):
    with get_session() as s:
        obj = s.query(BigPurchase).filter(BigPurchase.id == bp_id, BigPurchase.user_id == user_id).first()
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "big_purchases", bp_id, updates)
    return True


def delete_big_purchase(user_id, bp_id):
    with get_session() as s:
        obj = s.query(BigPurchase).filter(BigPurchase.id == bp_id, BigPurchase.user_id == user_id).first()
        if not obj:
            return False
        s.delete(obj)
        log_audit(s, user_id, "DELETE", "big_purchases", bp_id, {})
    return True


# ── Loans ─────────────────────────────────────────────────────────────────────

_LOAN_COLS = ["id","user_id","name","principal","currency","principal_eur",
              "annual_rate","start_date","term_months","payment_day","status",
              "early_repayment_surcharge_type","early_repayment_surcharge_value",
              "notes","deleted_at","created_at"]


def get_loans(user_id):
    with get_session() as s:
        rows = (s.query(Loan).filter(Loan.user_id == user_id,
                                    Loan.deleted_at.is_(None))
                .order_by(Loan.created_at.asc()).all())
    df = _to_df(rows, _LOAN_COLS)
    return _parse_dates(df, ["start_date", "created_at"])


def add_loan(user_id, row):
    loan_id = str(uuid.uuid4())
    with get_session() as s:
        obj = Loan(
            id=loan_id, user_id=user_id,
            name=row.get("name",""),
            principal=float(row.get("principal",0)), currency=row.get("currency","EUR"),
            principal_eur=float(row.get("principal_eur",0)),
            annual_rate=float(row.get("annual_rate",0)),
            start_date=row.get("start_date"), term_months=int(row.get("term_months",12)),
            payment_day=int(row.get("payment_day",1)),
            status=row.get("status","active"), notes=row.get("notes",""),
            early_repayment_surcharge_type=row.get("early_repayment_surcharge_type", "fixed"),
            early_repayment_surcharge_value=float(
                row.get("early_repayment_surcharge_value", 0.0) or 0.0),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "loans", loan_id, row)
    return loan_id


def update_loan(user_id, loan_id, updates):
    with get_session() as s:
        obj = s.query(Loan).filter(Loan.id == loan_id, Loan.user_id == user_id).first()
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        log_audit(s, user_id, "UPDATE", "loans", loan_id, updates)
    return True


def delete_loan(user_id, loan_id):
    with get_session() as s:
        obj = s.query(Loan).filter(Loan.id == loan_id, Loan.user_id == user_id).first()
        if not obj:
            return False
        obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "loans", loan_id, {})
    return True


def get_loan_payments(user_id, loan_id):
    """Payment history for a loan = non-deleted expenses linked to it."""
    with get_session() as s:
        rows = (s.query(Expense)
                .filter(Expense.user_id == user_id, Expense.loan_id == loan_id,
                        Expense.is_deleted.is_not(True))
                .order_by(Expense.date.asc()).all())
    df = _to_df(rows, _EXP_COLS)
    return _parse_dates(df, ["date", "created_at", "deleted_at"])


# ── Brokerage holdings ────────────────────────────────────────────────────────

_HOLD_COLS = ["id","user_id","symbol","name","quantity","currency",
              "cost_total","cost_eur","last_price","last_price_date",
              "deleted_at","created_at"]

_PRICE_COLS = ["id","holding_id","date","price"]


def get_holdings(user_id):
    with get_session() as s:
        rows = (s.query(Holding).filter(Holding.user_id == user_id,
                                        Holding.deleted_at.is_(None))
                .order_by(Holding.symbol.asc()).all())
    df = _to_df(rows, _HOLD_COLS)
    # A frame holds NULL as nan, which is not an empty currency.
    df["currency"] = df["currency"].fillna("EUR")
    return _parse_dates(df, ["last_price_date", "created_at"])


def add_holding(user_id, row):
    h_id = str(uuid.uuid4())
    with get_session() as s:
        obj = Holding(
            id=h_id, user_id=user_id,
            symbol=str(row.get("symbol","")).strip().upper(),
            name=row.get("name",""),
            quantity=float(row.get("quantity",0)),
            currency=row.get("currency","EUR"),
            cost_total=float(row.get("cost_total",0)),
            cost_eur=float(row.get("cost_eur",0)),
            last_price=float(row.get("last_price",0)),
            last_price_date=row.get("last_price_date"),
        )
        s.add(obj)
        log_audit(s, user_id, "CREATE", "holdings", h_id, row)
    return h_id


def update_holding(user_id, h_id, updates, session=None):
    with (nullcontext(session) if session else get_session()) as s:
        obj = s.query(Holding).filter(Holding.id == h_id, Holding.user_id == user_id).first()
        if not obj:
            return False
        for k, v in updates.items():
            if hasattr(obj, k):
                setattr(obj, k, v)
        if updates.keys() <= {"last_price", "last_price_date"}:
            # A market quote is not an edit. Keep updated_at, otherwise every
            # price refresh would conflict with offline edits on the phone.
            flag_modified(obj, "updated_at")
        log_audit(s, user_id, "UPDATE", "holdings", h_id, updates)
    return True


def delete_holding(user_id, h_id):
    with get_session() as s:
        obj = s.query(Holding).filter(Holding.id == h_id, Holding.user_id == user_id).first()
        if not obj:
            return False
        obj.deleted_at = _utcnow()
        log_audit(s, user_id, "DELETE", "holdings", h_id, {})
    return True


# ── FIFO holding lots (#15) ───────────────────────────────────────────────────

_HOLDING_LOT_COLS = ["id", "holding_id", "lot_date", "quantity",
                     "cost_total", "cost_eur", "rate_at_buy", "created_at"]

_PORTFOLIO_TX_COLS = [
    "id", "user_id", "holding_id", "broker", "account_ref", "external_id",
    "dedupe_key", "import_batch_id", "side", "trade_date", "settle_date",
    "symbol", "name", "quantity", "price", "currency", "fx_rate",
    "gross_eur", "fees_eur", "tax_eur", "net_cash_eur", "basis_eur",
    "lot_allocations", "raw_data", "created_at",
]


def get_portfolio_transactions(user_id):
    with get_session() as s:
        rows = (s.query(PortfolioTransaction)
                .filter(PortfolioTransaction.user_id == user_id)
                .order_by(PortfolioTransaction.trade_date.asc(),
                          PortfolioTransaction.created_at.asc()).all())
    return _parse_dates(_to_df(rows, _PORTFOLIO_TX_COLS),
                        ["trade_date", "settle_date", "created_at"])


def get_holding_lots(user_id, holding_id):
    """Open (unconsumed) lots for one holding, oldest first."""
    with get_session() as s:
        rows = (s.query(HoldingLot)
                .filter(HoldingLot.user_id == user_id,
                        HoldingLot.holding_id == holding_id,
                        HoldingLot.quantity > 1e-9)
                .order_by(HoldingLot.lot_date.asc().nullslast(),
                          HoldingLot.created_at.asc()).all())
    df = _to_df(rows, _HOLDING_LOT_COLS)
    return _parse_dates(df, ["lot_date", "created_at"])


def ensure_holding_lots_backfilled(user_id, session=None, holding_id=None):
    """#15 lazy migration: units of a holding that no lot covers get one lot with the
    rest of the cost. That is the whole holding from an older version, also if the user
    bought more of it later (NJO-179). Safe to call often."""
    with (nullcontext(session) if session else get_session()) as s:
        holdings = s.query(Holding).filter(Holding.user_id == user_id,
                                           Holding.quantity > 1e-9)
        if holding_id is not None:
            holdings = holdings.filter(Holding.id == holding_id)
        created = 0
        for h in holdings.all():
            lots = s.query(HoldingLot).filter(HoldingLot.holding_id == h.id).all()
            quantity = round(float(h.quantity) - sum(float(lot.quantity) for lot in lots), 8)
            if lots and quantity <= 1e-6:  # the smallest quantity that a sale can have
                continue
            cost_total, cost_eur = (
                max(0.0, round(float(getattr(h, name) or 0.0)
                               - sum(float(getattr(lot, name) or 0.0) for lot in lots), 6))
                for name in ("cost_total", "cost_eur"))
            rate_buy = (round(cost_total / cost_eur, 6)
                        if cost_eur > 0 and cost_total > 0 else 1.0)
            s.add(HoldingLot(
                user_id=user_id, holding_id=h.id,
                lot_date=h.created_at.date() if h.created_at else date.today(),
                quantity=quantity, cost_total=cost_total, cost_eur=cost_eur,
                rate_at_buy=rate_buy,
                created_at=h.created_at or _utcnow()))  # before a buy of the same day
            log_audit(s, user_id, "CREATE", "holding_lots", str(h.id),
                      {"backfill": True})
            created += 1
    return created


def add_holding_lot(user_id, holding_id, row):
    """Direct lot insert (tests + future buy flows); returns the lot id."""
    lot_id = str(uuid.uuid4())
    with get_session() as s:
        s.add(HoldingLot(
            id=lot_id, user_id=user_id, holding_id=holding_id,
            lot_date=row.get("lot_date") or date.today(),
            quantity=float(row.get("quantity", 0)),
            cost_total=float(row.get("cost_total", 0)),
            cost_eur=float(row.get("cost_eur", 0)),
            rate_at_buy=float(row.get("rate_at_buy", 1.0))))
        log_audit(s, user_id, "CREATE", "holding_lots", lot_id, row)
    return lot_id


def get_holding_prices(user_id):
    """Price snapshots joined with holdings, ordered by date.

    Rows created before the quantity/rate/value_eur columns existed have
    None/0 for those fields; callers fall back to today's quantity with an
    explicit "estimated" label.
    """
    with get_session() as s:
        rows = (s.query(HoldingPrice, Holding.symbol, Holding.user_id)
                .join(Holding, HoldingPrice.holding_id == Holding.id)
                .filter(Holding.user_id == user_id)
                .order_by(HoldingPrice.date.asc(), Holding.symbol.asc()).all())
    data = [{"holding_id": hp.holding_id, "symbol": sym, "date": hp.date,
             "price": hp.price, "quantity": hp.quantity, "rate": hp.rate,
             "value_eur": hp.value_eur}
            for hp, sym, _uid in rows]
    df = pd.DataFrame(data, columns=["holding_id","symbol","date","price",
                                     "quantity","rate","value_eur"])
    return _parse_dates(df, ["date"])


def add_holding_price(holding_id, price, when=None, quantity=None, rate=None,
                      session=None):
    """Append or update a daily price snapshot (one per holding per day).

    quantity/rate are recorded so the snapshot's EUR value is exact even if
    the user later changes the holding's quantity or the currency rates.
    value_eur = quantity * price / rate (price is in the holding's currency).
    """
    when = when or date.today()
    import math as _math
    qty = float(quantity) if quantity is not None else None
    rt = float(rate) if rate is not None else None
    if qty is not None and not _math.isfinite(qty):
        raise ValueError("quantity must be finite")
    if rt is not None and not _math.isfinite(rt):
        raise ValueError("rate must be finite")
    if price is not None and not _math.isfinite(float(price)):
        raise ValueError("price must be finite")
    if rt == 0:
        raise ValueError("rate must be non-zero")
    value = round(qty * float(price) / rt, 4) if (qty is not None and rt) else None
    with (nullcontext(session) if session else get_session()) as s:
        existing = (s.query(HoldingPrice)
                    .filter(HoldingPrice.holding_id == holding_id,
                            HoldingPrice.date == when).first())
        if existing:
            existing.price = float(price)
            if qty is not None:
                existing.quantity = qty
            if rt is not None:
                existing.rate = rt
            if value is not None:
                existing.value_eur = value
        else:
            s.add(HoldingPrice(holding_id=holding_id, date=when,
                               price=float(price),
                               quantity=qty or 0.0, rate=rt or 0.0,
                               value_eur=value or 0.0))
        # Price snapshots are data too: audit them (background refreshes
        # would otherwise leave an invisible write trail).
        owner = s.query(Holding).filter(Holding.id == holding_id).first()
        if owner is not None:
            log_audit(s, owner.user_id, "UPDATE", "holding_prices",
                      holding_id, {"price": float(price), "date": str(when)})
    return True


# ── Settings ──────────────────────────────────────────────────────────────────

_SETTINGS_DEFAULTS = {
    "exchange_rate": 117.0, "default_currency": "EUR", "monthly_budget": 0.0,
    "currency_rates": None, "rates_updated_at": None,
    "fun_money": 0.0, "fun_categories": None,
    "fun_bonus_amount": 0.0, "fun_bonus_month": None, "fun_bonuses": None,
    "travel_budget": 0.0, "travel_categories": None,
    "sent_markers": None,
    "salary_amount": 0.0, "salary_currency": "EUR", "salary_day": 1,
    "salary_active": False,
    "bill_reminder_days": 2, "weekly_summary": False,
    "weekly_summary_last_sent": None, "hourly_rate": 0.0,
    "email_alerts": False, "alert_email": None, "smtp_host": None,
    "smtp_port": 587, "smtp_user": None, "smtp_password_enc": None,
    "gh_backup_enabled": False, "gh_repo": None, "gh_token_enc": None,
    "gh_retention_days": 14, "gh_last_backup_at": None,
    "gh_last_status": None, "gh_last_error": None,
    "ai_provider": "none", "ai_local_model": None, "ai_local_gpu_layers": -1,
    "ai_local_context": 4096,
    "ai_api_base": None, "ai_api_model": None, "ai_api_key_enc": None,
    "ui_layout": {},
    # C1: user-editable one-tap presets; None/[] => built-in defaults.
    "quick_presets": None,
    # D2: % auto-allocation rules; None/{} => feature off.
    "auto_alloc_rules": None,
    # #15: realized/unrealized tax model; None => presets default.
    "tax_model": None,
    # #22: external API family (openai_compatible | anthropic | gemini).
    "ai_api_kind": None,
    # #26 E4: agent mutation guards.
    "agent_confirm_threshold_eur": 500.0,
    "agent_call_counts": None,
    # #26 E6: local IMAP poller (disabled while host is empty).
    "imap_host": None,
    "imap_user": None,
    "imap_app_password_enc": None,
}

def get_settings(user_id, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = s.query(UserSettings).filter(UserSettings.user_id == user_id).first()
        if not obj:
            return dict(_SETTINGS_DEFAULTS)
        return {k: getattr(obj, k, v) for k, v in _SETTINGS_DEFAULTS.items()}


def atomic_update_setting_json(user_id: int, column: str, updater) -> dict:
    """Atomically read-modify-write a JSON column in user_settings.

    updater: callable(dict) -> dict ; receives current value (dict) and returns new value.
    Runs in a single engine.begin() transaction so concurrent writers serialize
    via SQLite's busy_timeout/WAL.
    """
    if column not in UserSettings.__table__.columns:  # it goes into the SQL text
        raise ValueError(f"unknown settings column: {column}")
    import json as _json
    from sqlalchemy import text as _text
    engine = get_engine()
    with engine.begin() as conn:
        row = conn.execute(
            _text(f"SELECT {column} FROM user_settings WHERE user_id=:uid"),
            {"uid": int(user_id)}).fetchone()
        cur: dict = {}
        if row and row[0] is not None:
            raw = row[0]
            if isinstance(raw, str):
                try:
                    cur = _json.loads(raw) if raw else {}
                except Exception:
                    cur = {}
            elif isinstance(raw, dict):
                cur = dict(raw)
            else:
                try:
                    cur = dict(raw)
                except Exception:
                    cur = {}
        new_val = updater(dict(cur))
        conn.execute(
            _text(f"UPDATE user_settings SET {column}=:val WHERE user_id=:uid"),
            {"val": _json.dumps(new_val), "uid": int(user_id)})
        return new_val


def save_settings(user_id, settings_dict, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = s.query(UserSettings).filter(UserSettings.user_id == user_id).first()
        if not obj:
            obj = UserSettings(user_id=user_id)
            s.add(obj)
        for k, v in settings_dict.items():
            if k in ("id", "user_id"):
                # Ownership columns are server-managed — never re-own the row.
                continue
            if hasattr(obj, k):
                setattr(obj, k, v)
            else:
                # A typo'd key must not vanish silently (the caller would
                # read it back and believe the save succeeded).
                logger.warning("save_settings: ignoring unknown key %r", k)
        log_audit(s, user_id, "UPDATE", "user_settings", user_id, {"keys": list(settings_dict.keys())})
    return True


def get_salary_raises(user_id):
    """C2: raise history, newest first. Returns [] when none."""
    with get_session() as s:
        rows = (s.query(SalaryRaise)
                .filter(SalaryRaise.user_id == user_id)
                .order_by(SalaryRaise.effective_date.desc(),
                          SalaryRaise.created_at.desc())
                .all())
        return [{
            "id": r.id, "amount": float(r.amount or 0.0),
            "currency": r.currency or "EUR",
            "amount_eur": float(r.amount_eur or 0.0),
            "effective_date": r.effective_date,
            "note": r.note or "",
        } for r in rows]


def record_salary_raise(user_id, *, amount, currency, amount_eur,
                        effective_date, note="", session=None):
    """C2: ONE transaction = history row + fixed-salary bump + audit.

    The stored salary_amount moves to the new value FROM effective_date
    onward (item 5): raises belong to the fixed salary and increase it
    from that point on; the history table keeps the trail."""
    with (nullcontext(session) if session is not None else get_session()) as s:
        row = SalaryRaise(
            user_id=user_id,
            amount=float(amount), currency=currency,
            amount_eur=float(amount_eur),
            effective_date=effective_date, note=note or None,
        )
        s.add(row)
        obj = s.query(UserSettings).filter(UserSettings.user_id == user_id).first()
        if not obj:
            obj = UserSettings(user_id=user_id)
            s.add(obj)
        old_amount = float(getattr(obj, "salary_amount", 0.0) or 0.0)
        obj.salary_amount = float(amount)
        obj.salary_currency = currency
        obj.salary_active = True
        log_audit(s, user_id, "CREATE", "salary_raises", row.id, {
            "amount": float(amount), "currency": currency,
            "amount_eur": float(amount_eur),
            "effective_date": str(effective_date),
            "previous_salary_amount": old_amount,
        })
    return True


# ── Audit log ─────────────────────────────────────────────────────────────────

def get_audit_log(user_id, limit=200):
    with get_session() as s:
        rows = (s.query(AuditLog)
                .filter(AuditLog.user_id == user_id)
                .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
                .limit(limit).all())
    cols = ["id","user_id","action","table_name","record_id","details","timestamp","ip_address"]
    df = _to_df(rows, cols)
    return _parse_dates(df, ["timestamp"])


# ── Households ────────────────────────────────────────────────────────────────

def _random_invite_code(length=8):
    """Cryptographically secure random code (secrets, not the PRNG)."""
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _lock_membership(session, user_id):
    """Take the write lock before the membership is read, so that requests at
    the same moment run one after the other (NJO-58)."""
    session.query(User).filter(User.id == user_id).update(
        {User.household_id: User.household_id}, synchronize_session=False)


def create_household(user_id, name):
    with get_session() as s:
        _lock_membership(s, user_id)
        user = s.query(User).filter(User.id == user_id).first()
        if user is None:
            raise ValueError("User not found.")
        if user.household_id is not None:
            raise ValueError("Leave the current household before creating another.")
        code = _random_invite_code()
        for _ in range(5):  # invite codes are unique; retry on collision
            if not s.query(Household).filter(Household.invite_code == code).first():
                break
            code = _random_invite_code()
        else:
            # All retries collided (astronomically unlikely) — widen the space.
            code = _random_invite_code(8)
        hh = Household(name=name, invite_code=code, membership_revision=1)
        try:
            s.add(hh)
            s.flush()
        except Exception:
            s.rollback()
            code = _random_invite_code(8)
            hh = Household(name=name, invite_code=code, membership_revision=1)
            s.add(hh)
            s.flush()
        hh.owner_id = int(user_id)
        hh.share_prefs = dict(DEFAULT_SHARE_PREFS)
        if user:
            user.household_id = hh.id
        log_audit(s, user_id, "CREATE", "households", hh.id, {"name": name})
        return hh.id, code


# ── #21b: household admin (kick) + configurable sharing ─────────────────────

SHARE_AREAS = ("expenses", "budgets", "income", "loans")
SHARE_LEVELS = ("hidden", "visible", "editable")
DEFAULT_SHARE_PREFS = {"expenses": "editable", "budgets": "hidden",
                       "income": "hidden", "loans": "hidden"}


def get_share_prefs(household_id):
    """Merged prefs (defaults for missing areas) or None when unknown."""
    with get_session() as s:
        hh = s.query(Household).filter(Household.id == int(household_id)).first()
        if not hh:
            return None
        stored = dict(hh.share_prefs or {})
    merged = dict(DEFAULT_SHARE_PREFS)
    for area in SHARE_AREAS:
        v = str(stored.get(area, "")).strip().lower()
        if v in SHARE_LEVELS:
            merged[area] = v
    # expenses are the ledger itself: members always see and add to them.
    merged["expenses"] = "editable"
    return merged


def save_share_prefs(household_id, actor_id, prefs: dict):
    """Owner-only partial update of the sharing config. Bumps every member."""
    from sqlalchemy import text as _text
    with get_session() as s:
        hh = s.query(Household).filter(Household.id == int(household_id)).first()
        if not hh:
            raise ValueError("Household not found.")
        if int(hh.owner_id or -1) != int(actor_id):
            raise PermissionError("Only the household owner can change "
                                  "sharing settings.")
        stored = dict(hh.share_prefs or {})
        changed = {}
        for area, level in (prefs or {}).items():
            if area not in SHARE_AREAS or area == "expenses":
                continue                      # expenses stay editable
            if level not in SHARE_LEVELS:
                raise ValueError(f"Invalid share level {level!r} for {area}.")
            if stored.get(area) != level:
                stored[area] = level
                changed[area] = level
        if not changed:
            return False
        hh.share_prefs = stored
        log_audit(s, int(actor_id), "UPDATE", "households", int(household_id),
                  {"share_prefs": changed})
        s.commit()
    member_ids = [m["id"] for m in get_household_members(int(household_id))]
    for mid in member_ids:
        bump_data_revision(mid, include_household=False)
    return True


def is_household_owner(user_id: int, household_id: int | None = None) -> bool:
    with get_session() as s:
        u = s.query(User).filter(User.id == int(user_id)).first()
        if not u or not u.household_id:
            return False
        hid = int(household_id) if household_id else int(u.household_id)
        hh = s.query(Household).filter(Household.id == hid).first()
        return bool(hh and int(hh.owner_id or -1) == int(user_id))


def kick_household_member(actor_id: int, member_id: int):
    """Owner-only removal (#21b): clears membership, bumps EVERY member's
    revision including the removed one so all caches invalidate. Returns the
    kicked display name."""
    with get_session() as s:
        actor = s.query(User).filter(User.id == int(actor_id)).first()
        if not actor or not actor.household_id:
            raise ValueError("You don't belong to a household.")
        hh = s.query(Household).filter(Household.id == actor.household_id).first()
        if not hh:
            raise ValueError("Household not found.")
        if int(hh.owner_id or -1) != int(actor_id):
            raise PermissionError("Only the household owner can remove members.")
        if int(member_id) == int(actor_id):
            raise ValueError("Owners cannot kick themselves — use Leave.")
        member = s.query(User).filter(
            User.id == int(member_id),
            User.household_id == hh.id).first()
        if not member:
            raise ValueError("That person isn't a member of your household.")
        name = member.display_name or member.username
        remaining_members = (s.query(User).filter(
            User.household_id == hh.id,
            User.id != int(member_id)).order_by(User.id.asc()).all())
        successor = remaining_members[0] if remaining_members else None
        for dashboard in s.query(Dashboard).filter(
                Dashboard.user_id == int(member_id),
                Dashboard.scope == "HOUSEHOLD",
                Dashboard.household_id == hh.id).all():
            if successor is not None:
                dashboard_name = _unique_dashboard_name(
                    s, successor.id, dashboard.name, dashboard.id)
                dashboard.user_id = successor.id
                dashboard.name = dashboard_name
                dashboard.is_default = False
                dashboard.revision = int(dashboard.revision or 0) + 1
                dashboard.updated_at = _utcnow()
            else:
                dashboard.deleted_at = _utcnow()
                dashboard.is_default = False
                dashboard.revision = int(dashboard.revision or 0) + 1
                dashboard.updated_at = _utcnow()
        member.household_id = None
        hh.membership_revision = int(hh.membership_revision or 0) + 1
        log_audit(s, int(actor_id), "DELETE", "users", int(member_id),
                  {"kicked_from_household": int(hh.id)})
        s.commit()
        remaining_ids = [m["id"] for m in
                         get_household_members_after_commit(int(hh.id))]
    # bump everyone INCLUDING the removed member (their caches must drop the
    # shared rows); include_household=False — they no longer have one.
    for mid in list(remaining_ids) + [int(member_id)]:
        try:
            bump_data_revision(mid, include_household=False)
        except Exception:
            pass
    return name


def get_household_members_after_commit(household_id: int):
    return get_household_members(int(household_id))


def _unique_dashboard_name(session, user_id: int, name: str,
                           exclude_id: str | None = None) -> str:
    """Keep ownership transfers from violating per-user dashboard names."""
    base = str(name or "Dashboard").strip()[:120] or "Dashboard"
    for number in range(1, 1000):
        suffix = "" if number == 1 else f" ({number})"
        candidate = f"{base[:120 - len(suffix)]}{suffix}"
        query = session.query(Dashboard.id).filter(
            Dashboard.user_id == int(user_id), Dashboard.name == candidate)
        if exclude_id is not None:
            query = query.filter(Dashboard.id != exclude_id)
        if query.first() is None:
            return candidate
    raise ValueError("unable to allocate a unique dashboard name")


def regenerate_invite_code(user_id):
    """Rotate the household's invite code (revokes the old one). Returns the
    new code or None when the user has no household."""
    with get_session() as s:
        _lock_membership(s, user_id)
        u = s.query(User).filter(User.id == user_id).first()
        if not u or not u.household_id:
            return None
        hh = s.query(Household).filter(Household.id == u.household_id).first()
        if not hh:
            return None
        code = _random_invite_code()
        for _ in range(5):
            if not s.query(Household).filter(Household.invite_code == code).first():
                break
            code = _random_invite_code()
        else:
            code = _random_invite_code(8)
        hh.invite_code = code
        try:
            s.flush()
        except Exception:
            s.rollback()
            hh = s.query(Household).filter(Household.id == u.household_id).first()
            hh.invite_code = _random_invite_code(8)
            s.flush()
            code = hh.invite_code
        log_audit(s, user_id, "UPDATE", "households", hh.id,
                  {"invite_code_rotated": True})
        return code


def join_household(user_id, invite_code):
    with get_session() as s:
        _lock_membership(s, user_id)
        hh = s.query(Household).filter(Household.invite_code == invite_code.strip().upper()).first()
        if not hh:
            return False
        user = s.query(User).filter(User.id == user_id).first()
        if user:
            previous_id = user.household_id
            if previous_id is not None and int(previous_id) != int(hh.id):
                old = s.query(Household).filter(Household.id == previous_id).first()
                if old:
                    old.membership_revision = int(old.membership_revision or 0) + 1
                for dashboard in s.query(Dashboard).filter(
                        Dashboard.user_id == int(user_id),
                        Dashboard.household_id == previous_id).all():
                    dashboard.scope = "PERSONAL"
                    dashboard.household_id = None
                    dashboard.is_default = False
                    dashboard.revision = int(dashboard.revision or 0) + 1
                    dashboard.updated_at = _utcnow()
                remaining = (s.query(User).filter(
                    User.household_id == previous_id,
                    User.id != int(user_id)).order_by(User.id.asc()).all())
                if old and int(old.owner_id or -1) == int(user_id):
                    old.owner_id = int(remaining[0].id) if remaining else None
                user.household_id = hh.id
                for member in remaining:
                    bump_data_revision(member.id, include_household=False, session=s)
                s.flush()
                if not remaining and old:
                    s.query(Household).filter(Household.id == previous_id).delete()
            else:
                user.household_id = hh.id
            if previous_id is None or int(previous_id) != int(hh.id):
                hh.membership_revision = int(hh.membership_revision or 0) + 1
            bump_data_revision(user_id, include_household=True, session=s)
            log_audit(s, user_id, "UPDATE", "users", user_id, {"joined_household": hh.id})
            return True
    return False


def get_household_by_member(user_id):
    """The household a user belongs to (id, name, invite code) or None."""
    with get_session() as s:
        u = s.query(User).filter(User.id == user_id).first()
        if not u or not u.household_id:
            return None
        hh = s.query(Household).filter(Household.id == u.household_id).first()
        if not hh:
            return None
        return {"id": hh.id, "name": hh.name, "invite_code": hh.invite_code,
                "membership_revision": int(hh.membership_revision or 0)}


def get_household_members(household_id):
    with get_session() as s:
        members = s.query(User).filter(User.household_id == household_id).all()
        return [{"id": m.id, "display_name": m.display_name or m.username} for m in members]


def leave_household(user_id):
    with get_session() as s:
        _lock_membership(s, user_id)
        u = s.query(User).filter(User.id == user_id).first()
        if not u:
            return False
        hh_id = u.household_id
        u.household_id = None
        log_audit(s, user_id, "UPDATE", "users", user_id, {"left_household": True})
        # A household whose last member left is orphaned (its invite code
        # would still be valid) — remove it.
        if hh_id is not None:
            remaining = (s.query(User)
                         .filter(User.household_id == hh_id)
                         .order_by(User.id.asc()).all())
            household = s.query(Household).filter(Household.id == hh_id).first()
            if household:
                household.membership_revision = int(household.membership_revision or 0) + 1
            bump_data_revision(user_id, include_household=False, session=s)
            for member in remaining:
                bump_data_revision(member.id, include_household=False, session=s)
            if not remaining:
                has_dashboards = s.query(Dashboard.id).filter(
                    Dashboard.household_id == hh_id).first()
                if has_dashboards:
                    dashboards = s.query(Dashboard).filter(
                        Dashboard.household_id == hh_id).all()
                    for dashboard in dashboards:
                        dashboard.is_default = False
                        dashboard.scope = "PERSONAL"
                        dashboard.household_id = None
                        dashboard.revision = int(dashboard.revision or 0) + 1
                        dashboard.updated_at = _utcnow()
                    s.flush()
                s.query(Household).filter(Household.id == hh_id).delete()
            else:
                # #21b: a departing OWNER hands ownership to the next-lowest
                # member so the household keeps an admin; prefs survive.
                hh = s.query(Household).filter(Household.id == hh_id).first()
                if hh and int(hh.owner_id or -1) == int(user_id):
                    hh.owner_id = int(remaining[0].id)
                    log_audit(s, int(remaining[0].id), "UPDATE",
                              "households", int(hh.id),
                              {"owner_transferred": True})
                # A departing member's shared dashboards cannot retain a
                # household scope after their membership is cleared.
                for dashboard in s.query(Dashboard).filter(
                        Dashboard.user_id == int(user_id),
                        Dashboard.household_id == hh_id).all():
                    dashboard.is_default = False
                    dashboard.scope = "PERSONAL"
                    dashboard.household_id = None
                    dashboard.revision = int(dashboard.revision or 0) + 1
                    dashboard.updated_at = _utcnow()
    return True


_HH_EXP_COLS = _EXP_COLS + ["member"]


def get_household_expenses(household_id, include_deleted=False):
    with get_session() as s:
        rows = (s.query(Expense, User.display_name, User.username)
                .join(User, Expense.user_id == User.id)
                .filter(User.household_id == household_id))
        if not include_deleted:
            rows = rows.filter(Expense.is_deleted.is_not(True))
        rows = rows.order_by(Expense.date.desc()).all()
    data = []
    for exp, display_name, username in rows:
        rec = {c: getattr(exp, c) for c in _EXP_COLS}
        rec["member"] = display_name or username
        data.append(rec)
    df = pd.DataFrame(data, columns=_HH_EXP_COLS)
    return _parse_dates(df, ["date", "created_at", "deleted_at"])


# ── User helpers (used by auth.py) ────────────────────────────────────────────

def create_user(username, email, password_hash, display_name, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        user = User(username=username, email=email,
                    password_hash=password_hash,
                    display_name=display_name or username)
        s.add(user)
        s.flush()
        uid = user.id
        settings = UserSettings(user_id=uid)
        s.add(settings)
        log_audit(s, uid, "REGISTER", "users", uid, {"username": username})
        return uid


def get_user_by_username(username):
    # Normalise to lowercase — usernames are stored lowercase since registration normalises them
    username = username.strip().lower()
    with get_session() as s:
        u = (s.query(User)
               .filter(User.username == username)
               .first())
        if not u:
            return None
        return {
            "id": u.id, "username": u.username, "email": u.email,
            "password_hash": u.password_hash, "display_name": u.display_name or u.username,
            "household_id": u.household_id, "onboarding_complete": u.onboarding_complete,
        }


def username_exists(username):
    username = username.strip().lower()
    with get_session() as s:
        return s.query(User).filter(User.username == username).first() is not None


def email_exists(email):
    with get_session() as s:
        return s.query(User).filter(User.email == email).first() is not None


def set_onboarding_complete(user_id):
    with get_session() as s:
        u = s.query(User).filter(User.id == user_id).first()
        if u:
            u.onboarding_complete = True
            log_audit(s, user_id, "UPDATE", "users", user_id,
                      {"onboarding_complete": True})


def update_user_password(user_id, new_hash, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        u = s.query(User).filter(User.id == user_id).first()
        if u:
            u.password_hash = new_hash
            log_audit(s, user_id, "UPDATE", "users", user_id, {"field": "password"})
            return True
    return False


def update_user_display_name(user_id, display_name, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        u = s.query(User).filter(User.id == user_id).first()
        if u:
            u.display_name = display_name
            log_audit(s, user_id, "UPDATE", "users", user_id,
                      {"display_name": display_name})
            return True
    return False


@_ml_lifecycle
def delete_user_account(user_id):
    """Hard delete all user data."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        return False
    with get_session() as s:
        if s.query(User.id).filter(User.id == user_id).first() is None:
            return False
        holding_ids = [h.id for h in s.query(Holding).filter(Holding.user_id == user_id).all()]
        if holding_ids:
            s.query(HoldingPrice).filter(HoldingPrice.holding_id.in_(holding_ids)).delete(
                synchronize_session=False)
        s.query(MlFeedbackEvent).filter(MlFeedbackEvent.user_id == user_id).delete(
            synchronize_session=False)
        s.query(UserTaxonomy).filter(UserTaxonomy.user_id == user_id).delete(
            synchronize_session=False)
        s.query(IncomeTemplate).filter(IncomeTemplate.user_id == user_id).delete(
            synchronize_session=False)
        deleting_user = s.query(User).filter(User.id == user_id).first()
        household_members = []
        if deleting_user and deleting_user.household_id:
            household_members = (s.query(User).filter(
                User.household_id == deleting_user.household_id,
                User.id != int(user_id)).order_by(User.id.asc()).all())
        for dashboard in s.query(Dashboard).filter(Dashboard.user_id == user_id).all():
            if dashboard.scope == "HOUSEHOLD" and household_members:
                dashboard_name = _unique_dashboard_name(
                    s, household_members[0].id, dashboard.name, dashboard.id)
                dashboard.user_id = household_members[0].id
                dashboard.name = dashboard_name
                dashboard.is_default = False
                dashboard.revision = int(dashboard.revision or 0) + 1
                dashboard.updated_at = _utcnow()
                s.query(SyncExtraFields).filter(
                    SyncExtraFields.table_name == "dashboards",
                    SyncExtraFields.record_id == dashboard.id).update(
                        {SyncExtraFields.user_id: dashboard.user_id},
                        synchronize_session=False)
            else:
                s.delete(dashboard)
        s.query(Trip).filter(Trip.user_id == user_id).delete(
            synchronize_session=False)
        s.query(MlModel).filter(MlModel.user_id == user_id).delete(
            synchronize_session=False)
        s.query(HoldingLot).filter(HoldingLot.user_id == user_id).delete(
            synchronize_session=False)
        s.query(PortfolioTransaction).filter(
            PortfolioTransaction.user_id == user_id).delete(synchronize_session=False)
        s.query(Holding).filter(Holding.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Device).filter(Device.user_id == user_id).delete(
            synchronize_session=False)
        s.query(UserMilestone).filter(UserMilestone.user_id == user_id).delete(
            synchronize_session=False)
        s.query(CustomMilestone).filter(CustomMilestone.user_id == user_id).delete(
            synchronize_session=False)
        s.query(SyncConflict).filter(SyncConflict.user_id == user_id).delete(
            synchronize_session=False)
        s.query(IncomeAllocation).filter(IncomeAllocation.user_id == user_id).delete(
            synchronize_session=False)
        s.query(SyncExtraFields).filter(SyncExtraFields.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Loan).filter(Loan.user_id == user_id).delete(
            synchronize_session=False)
        s.query(BigPurchase).filter(BigPurchase.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Expense).filter(Expense.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Income).filter(Income.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Savings).filter(Savings.user_id == user_id).delete(
            synchronize_session=False)
        s.query(SavingsAccount).filter(SavingsAccount.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Budget).filter(Budget.user_id == user_id).delete(
            synchronize_session=False)
        s.query(Recurring).filter(Recurring.user_id == user_id).delete(
            synchronize_session=False)
        s.query(UserSettings).filter(UserSettings.user_id == user_id).delete(
            synchronize_session=False)
        s.query(SalaryRaise).filter(SalaryRaise.user_id == user_id).delete(
            synchronize_session=False)
        s.query(AuditLog).filter(AuditLog.user_id == user_id).delete(
            synchronize_session=False)
        s.query(MutationIdempotency).filter(
            MutationIdempotency.actor_id == user_id).delete(
                synchronize_session=False)
        # Household dashboards may outlive their creator.  Detach and
        # tombstone them before deleting the last household member so the
        # household FK can be removed without leaving invalid shared state.
        # Remove a now-empty household (its invite code should not outlive
        # its last member).
        hh_id = None
        u = s.query(User).filter(User.id == user_id).first()
        if u is not None:
            hh_id = u.household_id
        if hh_id is not None:
            household = s.query(Household).filter(Household.id == hh_id).first()
            remaining_members = (s.query(User)
                                 .filter(User.household_id == hh_id,
                                         User.id != int(user_id))
                                 .order_by(User.id.asc()).all())
            if household:
                household.membership_revision = int(household.membership_revision or 0) + 1
            if (household and int(household.owner_id or -1) == int(user_id)
                    and remaining_members):
                household.owner_id = int(remaining_members[0].id)
                log_audit(s, int(remaining_members[0].id), "UPDATE",
                          "households", int(hh_id),
                          {"owner_transferred": True})
            for member in remaining_members:
                bump_data_revision(member.id, include_household=False, session=s)
        s.query(User).filter(User.id == user_id).delete()
        if hh_id is not None:
            remaining = s.query(User).filter(User.household_id == hh_id).count()
            if remaining == 0:
                for dashboard in s.query(Dashboard).filter(
                        Dashboard.household_id == hh_id).all():
                    dashboard.scope = "PERSONAL"
                    dashboard.household_id = None
                    dashboard.deleted_at = _utcnow()
                    dashboard.is_default = False
                    dashboard.revision = int(dashboard.revision or 0) + 1
                    dashboard.updated_at = _utcnow()
                s.flush()
                s.query(Household).filter(Household.id == hh_id).delete()
    try:
        from ml.artifacts import _remove_user_artifacts
        from ml.registry import _persist_guard
        with _persist_guard():
            _remove_user_artifacts(user_id)
    except Exception as exc:
        logger.warning("could not remove ML artifacts for user %s: %s", user_id, exc)
    return True


# ── Backups (SQLite only) ─────────────────────────────────────────────────────

# When and why the last backup failed, None after a good one. Only in memory: the
# usual cause is a full disk or a missing folder, and the daily job tries at each start.
LAST_BACKUP_ERROR = None


def _copy_database(dest, check=False):
    """Copy the open database to dest. The copy gets its name only when it is complete
    and, with check, when SQLite finds no fault in it."""
    global LAST_BACKUP_ERROR
    tmp = f"{dest}.tmp"
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        src = _raw_connect(DB_PATH)
        try:
            dst = _raw_connect(tmp)
            try:
                with dst:
                    src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        if check:
            con = _raw_connect(tmp)
            try:
                result = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
            if result != "ok":
                raise RuntimeError(f"the copy of the database is damaged: {result}")
        os.replace(tmp, dest)
    except Exception as exc:
        LAST_BACKUP_ERROR = f"{datetime.now():%Y-%m-%d %H:%M}: {exc}"
        for leftover in (tmp, f"{tmp}-wal", f"{tmp}-shm"):
            try:
                os.remove(leftover)
            except OSError:
                pass
        raise
    LAST_BACKUP_ERROR = None


def _backup_before_migration():
    """Keep a checked copy of the file as it is before the schema change."""
    prefix = f"before_schema_{SCHEMA_NUMBER}_"
    _copy_database(os.path.join(
        BACKUP_DIR, f"{prefix}{datetime.now():%Y-%m-%d_%H%M%S}_{uuid.uuid4().hex[:6]}.db"),
        check=True)
    copies = sorted((f for f in os.listdir(BACKUP_DIR)
                     if f.startswith("before_schema_") and f.endswith(".db")),
                    key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)))
    # A migration that fails is tried again on a file that is already partly changed.
    # Only the first copy for this number shows the data from before.
    first = next(f for f in copies if f.startswith(prefix))
    for old in copies[:-3]:
        if old != first:
            try:
                os.remove(os.path.join(BACKUP_DIR, old))
            except OSError:
                pass


def backup_db(force: bool = False):
    """Copy the SQLite database into BACKUP_DIR (WAL-safe, stays encrypted).

    Without force: one backup per day (a ".last_backup" marker is checked).
    With force=True: ALWAYS take a fresh, timestamped snapshot — a second
    manual backup on the same day must capture changes made after the
    morning backup, not silently return the morning file.

    Writes are atomic: the copy lands in a temp file first, then
    os.replace() moves it into place.

    Returns the backup path, or None when not applicable / already done today.
    """
    engine = get_engine()
    if engine.dialect.name != "sqlite" or not os.path.exists(DB_PATH):
        return None

    today = date.today()
    marker = os.path.join(BACKUP_DIR, ".last_backup")
    try:
        with open(marker, "r", encoding="utf-8") as f:
            last = f.read().strip()
    except OSError:
        last = None
    if not force and last == today.isoformat():
        return None

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = os.path.join(BACKUP_DIR,
                        f"expense_tracker_{stamp}_{uuid.uuid4().hex[:6]}.db")
    _copy_database(dest)

    # The marker is bookkeeping only: a failed write must not turn a
    # successful backup into an exception for the caller.
    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write(today.isoformat())
    except OSError:
        pass

    # Prune old backups
    try:
        from utils import BACKUP_RETENTION_DAYS
        retention = BACKUP_RETENTION_DAYS
    except Exception:
        retention = 30
    for fn in os.listdir(BACKUP_DIR):
        if not (fn.startswith("expense_tracker_") and fn.endswith(".db")):
            continue
        try:
            d = date.fromisoformat(fn[len("expense_tracker_"):][:10])
        except ValueError:
            continue
        if (today - d).days > retention:
            try:
                os.remove(os.path.join(BACKUP_DIR, fn))
            except OSError:
                pass
    return dest


# ── Devices (phone pairing / sync) ───────────────────────────────────────────

TOKEN_LIFETIME_DAYS = 90  # device tokens expire; sync refreshes the window


def _naive_utc(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def create_pairing_device(user_id):
    """Create a pending device row with a pairing code. Returns (device_id, code)."""
    with get_session() as s:
        code = _random_invite_code(6)
        for _ in range(5):  # codes must be unique while active
            if not s.query(Device).filter(Device.pairing_code == code).first():
                break
            code = _random_invite_code(6)
        else:
            # All retries collided (astronomically unlikely) — widen the space.
            code = _random_invite_code(8)
        dev = Device(user_id=user_id, pairing_code=code)
        try:
            s.add(dev)
            s.flush()
        except Exception:
            s.rollback()
            code = _random_invite_code(8)
            dev = Device(user_id=user_id, pairing_code=code)
            s.add(dev)
            s.flush()
        dev_id = dev.id
        log_audit(s, user_id, "CREATE", "devices", dev_id,
                  {"pairing_code_created": True})
    return dev_id, code


def complete_pairing(code, device_name="Phone", token=None, *, over_https=False):
    """Validate a pairing code and bind a token. Returns token or None.

    The consume step is a single conditional UPDATE (WHERE pairing_code =
    code) so two concurrent /api/pair calls with the same code cannot both
    succeed — the second one finds no row to update.
    """
    import hashlib
    code = (code or "").strip().upper()
    token = token or __import__("secrets").token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    with get_session() as s:
        dev_before = s.query(Device).filter(Device.pairing_code == code).first()
        if dev_before is None:
            return None
        old_name = dev_before.name
        updates = {
            "pairing_code": None,
            "token_hash": token_hash,
            "token_expires_at": now_naive + timedelta(days=TOKEN_LIFETIME_DAYS),
            "paired_over_https": over_https,
        }
        if device_name:
            updates["name"] = device_name
        res = (s.query(Device)
               .filter(Device.pairing_code == code)
               .update(updates, synchronize_session=False))
        if res != 1:
            return None
        dev = s.query(Device).filter(Device.token_hash == token_hash).first()
        if dev is None:
            return None
        # Codes expire after 10 minutes — verify AFTER the atomic claim and
        # undo when the claimed code was already stale (restoring the name
        # the caller may have overwritten).
        if (now_naive - _naive_utc(dev.created_at)) > timedelta(minutes=10):
            dev.token_hash = None
            dev.token_expires_at = None
            dev.pairing_code = code
            dev.name = old_name
            log_audit(s, dev.user_id, "UPDATE", "devices", dev.id,
                      {"pairing_expired": True})
            return None
        log_audit(s, dev.user_id, "UPDATE", "devices", dev.id,
                  {"paired": True, "name": dev.name})
        return token


def get_devices(user_id):
    with get_session() as s:
        rows = s.query(Device).filter(Device.user_id == user_id,
                                      Device.token_hash.isnot(None)).all()
        return [{"id": d.id, "name": d.name, "created_at": d.created_at,
                 "last_sync_at": d.last_sync_at,
                 "token_expires_at": d.token_expires_at} for d in rows]


def device_cursor_state(session, user_id, device_id):
    """The device's last cursor and the cursors issued to all the user's paired phones."""
    rows = session.query(Device.id, Device.last_sync_at, Device.issued_cursors).filter(
        Device.user_id == user_id, Device.token_hash.isnot(None)).all()
    last_sync = next((_naive_utc(last) for row_id, last, _issued in rows
                      if row_id == device_id), None)
    cursors = ({last for _row_id, last, _issued in rows if last}
               | {datetime.fromisoformat(c) for _row_id, _last, issued in rows
                  for c in (issued or "").split()})
    return last_sync, cursors


def forget_future_cursors(*, session=None):
    """Drop the sync cursors that are later than the time of this PC.

    A clock that ran ahead gave them: on the PC that the data comes from, or here before
    it was corrected. A change that this PC makes now gets an earlier time, so such a
    cursor would hide it (NJO-177). The phone then gets every row again."""
    with (nullcontext(session) if session is not None else get_session()) as s:
        _forget_future_cursors(s.connection())


def _forget_future_cursors(conn):
    devices = conn.execute(
        select(Device.id, Device.last_sync_at, Device.issued_cursors)
        .where(Device.last_sync_at.isnot(None))).all()
    now = _utcnow().replace(tzinfo=None)  # after the read, so later than our own cursors
    for dev in devices:
        issued = (dev.issued_cursors or "").split()
        kept = [c for c in issued if datetime.fromisoformat(c) <= now]
        last = _naive_utc(dev.last_sync_at)
        if last > now:
            last = max(map(datetime.fromisoformat, kept), default=None)
        elif len(kept) == len(issued):
            continue
        conn.execute(update(Device).where(Device.id == dev.id).values(
            last_sync_at=last, issued_cursors=" ".join(kept)))


def device_by_token(token):
    """Resolve a device (and its user) from a raw token. Returns dict or None.

    Expired tokens are rejected (sync refreshes the window on each use)."""
    import hashlib
    h = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
    with get_session() as s:
        dev = s.query(Device).filter(Device.token_hash == h).first()
        if not dev:
            return None
        exp = _naive_utc(dev.token_expires_at)
        if exp is not None and _naive_utc(datetime.now(timezone.utc)) > exp:
            return None  # token expired — re-pair the device
        return {"id": dev.id, "user_id": dev.user_id, "name": dev.name,
                "last_sync_at": _naive_utc(dev.last_sync_at),
                "paired_over_https": bool(dev.paired_over_https)}


def new_sync_cursor(device_id):
    """The current time, taken while no other write is open.

    An edit gets its updated_at before its commit. The write below waits for
    such an edit, so the sync that uses this cursor sees it (NJO-35)."""
    with get_session() as s:
        s.query(Device).filter(Device.id == device_id).update(
            {Device.last_sync_at: Device.last_sync_at}, synchronize_session=False)
        return _utcnow().replace(tzinfo=None)


CURSORS_KEPT = 200  # for each phone; an edit rarely waits over more than one sync


def touch_device_sync(device_id, synced_at=None):
    with get_session() as s:
        dev = s.query(Device).filter(Device.id == device_id).first()
        if dev:
            issued = (dev.issued_cursors or "").split()
            last = dev.last_sync_at and _naive_utc(dev.last_sync_at).isoformat()
            if last and last not in issued:  # from a PC version without issued_cursors
                issued.append(last)
            dev.last_sync_at = (_naive_utc(synced_at) if synced_at is not None
                                else _utcnow())
            dev.issued_cursors = " ".join(
                [*issued, _naive_utc(dev.last_sync_at).isoformat()][-CURSORS_KEPT:])
            # Sliding window: an actively syncing device stays valid.
            dev.token_expires_at = _utcnow() + timedelta(days=TOKEN_LIFETIME_DAYS)


def revoke_device(user_id, device_id, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        dev = s.query(Device).filter(Device.id == device_id,
                                     Device.user_id == user_id).first()
        if not dev:
            return False
        s.delete(dev)
        log_audit(s, user_id, "DELETE", "devices", device_id, {})
    return True


# ── Milestones (persistent unlocks + rewards) ────────────────────────────────

def get_earned_milestone_ids(user_id):
    with get_session() as s:
        rows = (s.query(UserMilestone)
                .filter(UserMilestone.user_id == user_id).all())
        return {m.milestone_id for m in rows}


def record_milestones(user_id, milestone_ids):
    """Persist newly earned milestones; INSERT OR IGNORE + the unique
    (user_id, milestone_id) index make this atomic — concurrent sessions
    can never both record the same badge (which would double its reward).

    Returns the ids THIS caller actually inserted."""
    from sqlalchemy import text
    engine = get_engine()
    inserted = []
    with engine.begin() as conn:
        for mid in milestone_ids:
            result = conn.execute(text(
                "INSERT OR IGNORE INTO user_milestones (user_id, milestone_id, earned_at)"
                " VALUES (:uid, :mid, :now)"),
                {"uid": user_id, "mid": mid, "now": _utcnow()})
            if result.rowcount == 1:
                inserted.append(mid)
    if inserted:
        with get_session() as s:
            for mid in inserted:
                log_audit(s, user_id, "CREATE", "user_milestones", mid, {})
    return inserted


# ── Custom milestones (user-created goals with fun-money rewards) ─────────────

CUSTOM_MILESTONE_METRICS = (
    "expenses_count", "expenses_eur", "income_eur",
    "savings_balance", "streak_days", "categories_count",
)

_CUSTOM_MS_COLS = ["id", "user_id", "title", "metric", "target", "reward",
                   "achieved_at", "created_at"]


def add_custom_milestone(user_id, row, session=None):
    """Create a custom milestone. Validates metric, finite positive target,
    and a finite non-negative reward."""
    import math as _math
    metric = str(row.get("metric") or "")
    if metric not in CUSTOM_MILESTONE_METRICS:
        raise ValueError(f"unknown metric '{metric}'")
    target = float(row.get("target", 0))
    reward = float(row.get("reward", 0) or 0)
    if not _math.isfinite(target) or target <= 0:
        raise ValueError("target must be a positive number")
    if not _math.isfinite(reward) or reward < 0:
        raise ValueError("reward must be zero or a positive number")
    title = str(row.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    ms_id = str(uuid.uuid4())
    with (nullcontext(session) if session is not None else get_session()) as s:
        s.add(CustomMilestone(id=ms_id, user_id=user_id, title=title[:200],
                              metric=metric, target=target, reward=reward))
        log_audit(s, user_id, "CREATE", "custom_milestones", ms_id,
                  {"title": title, "metric": metric, "target": target,
                   "reward": reward})
    return ms_id


def get_custom_milestones(user_id):
    with get_session() as s:
        rows = (s.query(CustomMilestone)
                .filter(CustomMilestone.user_id == user_id)
                .order_by(CustomMilestone.created_at.asc()).all())
    df = _to_df(rows, _CUSTOM_MS_COLS)
    return _parse_dates(df, ["achieved_at", "created_at"])


def delete_custom_milestone(user_id, ms_id, session=None):
    with (nullcontext(session) if session is not None else get_session()) as s:
        obj = (s.query(CustomMilestone)
               .filter(CustomMilestone.id == ms_id,
                       CustomMilestone.user_id == user_id).first())
        if not obj:
            return False
        log_audit(s, user_id, "DELETE", "custom_milestones", ms_id,
                  {"title": obj.title})
        s.delete(obj)
    return True


def mark_custom_milestone_achieved(user_id, ms_id):
    """Atomically mark a milestone achieved.

    Returns True only for the ONE caller whose conditional UPDATE won the
    race — concurrent sessions (two browser tabs rerunning the award flow)
    can never both mark it and double-queue the reward."""
    from sqlalchemy import text
    engine = get_engine()
    with engine.begin() as conn:
        result = conn.execute(text(
            "UPDATE custom_milestones SET achieved_at = :now "
            "WHERE id = :id AND user_id = :uid AND achieved_at IS NULL"),
            {"now": _utcnow(), "id": ms_id, "uid": user_id})
        won = result.rowcount == 1
    if won:
        with get_session() as s:
            log_audit(s, user_id, "UPDATE", "custom_milestones", ms_id,
                      {"achieved": True})
    return won


# ── Sync conflicts ───────────────────────────────────────────────────────────

def add_sync_conflict(user_id, table_name, record_id, device_value, server_value):
    if table_name == "dashboards":
        record_id = canonical_dashboard_id(record_id)
    with get_session() as s:
        c = SyncConflict(
            user_id=user_id, table_name=table_name, record_id=record_id,
            device_value=device_value, server_value=server_value,
        )
        s.add(c)
        s.flush()
        cid = c.id
    return cid


def get_sync_conflicts(user_id, resolved=False):
    with get_session() as s:
        rows = (s.query(SyncConflict)
                .filter(SyncConflict.user_id == user_id,
                        SyncConflict.resolved == resolved)
                .order_by(SyncConflict.created_at.desc()).all())
        result = []
        for c in rows:
            record_id = c.record_id
            if c.table_name == "dashboards":
                try:
                    record_id = canonical_dashboard_id(record_id)
                except ValueError:
                    pass
            result.append({"id": c.id, "table_name": c.table_name,
                           "record_id": record_id,
                           "device_value": c.device_value,
                           "server_value": c.server_value,
                           "created_at": c.created_at})
        return result


def resolve_sync_conflict(user_id, conflict_id):
    with get_session() as s:
        c = s.query(SyncConflict).filter(SyncConflict.id == conflict_id,
                                         SyncConflict.user_id == user_id).first()
        if not c:
            return False
        c.resolved = True
        log_audit(s, user_id, "UPDATE", "sync_conflicts", conflict_id, {"resolved": True})
    return True


_SYNC_MODELS = {"expenses": Expense, "income": Income, "savings": Savings,
                "savings_accounts": SavingsAccount,
                # Sync v3 (mobile Phase 2): additive whitelist extension so
                # conflict resolution can also apply loans + holdings.
                "loans": Loan, "holdings": Holding, "trips": Trip,
                # r24: recurring syncs; budgets excluded — integer PK is
                # incompatible with client-minted string ids (see sync_core).
                "recurring": Recurring, "dashboards": Dashboard}


def _dashboard_record_by_id(session, record_id):
    """Resolve one dashboard identity, rejecting ambiguous legacy aliases."""
    canonical_id = canonical_dashboard_id(record_id)
    matches = [dashboard for dashboard in session.query(Dashboard).all()
               if dashboard_id_matches(dashboard.id, canonical_id)]
    if len(matches) > 1:
        raise ValueError("dashboard id has ambiguous alternate representations")
    return canonical_id, matches[0] if matches else None


def apply_record_fields(user_id, table_name, record_id, fields) -> bool:
    """Generic field update used by 'keep device value' conflict resolution
    and the sync API. Protected fields are ignored; ISO date/datetime strings
    from the JSON-serialised device value are coerced back to real date
    objects so they never land as strings in Date columns."""
    with get_session() as s:
        if table_name == "dashboards":
            record_id = canonical_dashboard_id(record_id)
            import sync_core
            rates = sync_core._get_user_rates(user_id)
            known, extra = sync_core.split_unknown_fields(table_name, fields)
            fields, errors = sync_core.validate_fields(table_name, known, rates=rates)
            if errors:
                raise ValueError("; ".join(errors))
            fields.update(extra)
        return _apply_record_fields_in_session(
            s, user_id, table_name, record_id, fields)


def _apply_record_fields_in_session(session, user_id, table_name, record_id,
                                    fields) -> bool:
    """Apply already-selected fields without opening a second transaction."""
    model = _SYNC_MODELS.get(table_name)
    if not model:
        return False
    if table_name == "dashboards":
        record_id, obj = _dashboard_record_by_id(session, record_id)
        if obj is not None and int(obj.user_id) != int(user_id):
            obj = None
    else:
        obj = (session.query(model)
               .filter(model.id == record_id, model.user_id == user_id).first())
    if not obj:
        return False
    if table_name == "expenses" and "trip_id" in fields and fields["trip_id"] is not None:
        if not session.query(Trip.id).filter(
                Trip.id == str(fields["trip_id"]), Trip.user_id == user_id,
                Trip.deleted_at.is_(None)).first():
            raise ValueError("trip_id does not belong to this user")
    if (hasattr(obj, "is_deleted") and obj.is_deleted
            and fields.get("is_deleted") is False
            and "is_deleted" in fields):
        raise ValueError("cannot restore a deleted record")
    if (hasattr(obj, "deleted_at") and obj.deleted_at is not None
            and fields.get("deleted_at") is None
            and "deleted_at" in fields):
        raise ValueError("cannot restore a deleted trip")
    if table_name == "dashboards":
        import sync_core
        fields = dict(fields)
        sync_core._normalize_dashboard_fields(
            session, user_id, fields, existing=obj)
        if obj.deleted_at is not None or fields.get("deleted_at") is not None:
            fields["is_default"] = False
    if table_name == "dashboards" and fields.get("is_default") is True:
        now = _utcnow()
        for sibling in session.query(Dashboard).filter(
                Dashboard.user_id == user_id,
                Dashboard.id != obj.id,
                Dashboard.is_default.is_(True),
                Dashboard.deleted_at.is_(None)).all():
            sibling.is_default = False
            sibling.revision = int(sibling.revision or 0) + 1
            sibling.updated_at = now
    for k, v in fields.items():
        if k in ("id", "user_id", "created_at", "updated_at", "revision"):
            continue
        if hasattr(obj, k):
            col = obj.__table__.columns.get(k)
            if isinstance(v, str) and col is not None:
                if isinstance(col.type, DateTime):
                    try:
                        v = datetime.fromisoformat(
                            v.replace("Z", "+00:00")).replace(tzinfo=None)
                    except ValueError:
                        continue
                elif isinstance(col.type, Date):
                    try:
                        v = date.fromisoformat(v[:10])
                    except ValueError:
                        continue
            setattr(obj, k, v)
    from sync_core import split_unknown_fields, store_extra_fields
    store_extra_fields(session, table_name, obj,
                       split_unknown_fields(table_name, fields)[1])
    if table_name in ("trips", "dashboards"):
        obj.revision = int(obj.revision or 0) + 1
        obj.updated_at = _utcnow()
    if table_name == "trips" and fields.get("deleted_at") is not None:
        session.query(Expense).filter(
            Expense.user_id == user_id, Expense.trip_id == record_id
        ).update({Expense.trip_id: None, Expense.updated_at: obj.updated_at},
                 synchronize_session=False)
    log_audit(session, user_id, "UPDATE", table_name, record_id,
              {"fields": list(fields.keys()), "via": "sync"})
    return True


def resolve_sync_conflict_atomic(user_id, conflict_id, choice, session=None, check=None):
    """Claim and resolve one conflict, including an optional device write.

    The unresolved conditional update is the claim. No record write occurs
    unless that update wins, and validation errors roll the claim back.
    Returns None for an unknown/cross-user conflict and a ``resolved=False``
    result when another caller already claimed it. A caller that passes
    ``session`` owns the transaction and the data-revision bump.
    ``check(session, conflict)`` can refuse the device write by raising: nobody
    can change the record between it and the write.
    """
    with (nullcontext(session) if session is not None else get_session()) as s:
        claimed = (s.query(SyncConflict)
                   .filter(SyncConflict.id == conflict_id,
                           SyncConflict.user_id == user_id,
                           SyncConflict.resolved.is_(False))
                   .update({SyncConflict.resolved: True},
                           synchronize_session=False))
        if claimed != 1:
            existing = (s.query(SyncConflict)
                        .filter(SyncConflict.id == conflict_id,
                                SyncConflict.user_id == user_id).first())
            if not existing:
                return None
            return {"resolved": False, "applied": False,
                    "choice": choice}
        existing = (s.query(SyncConflict)
                    .filter(SyncConflict.id == conflict_id,
                            SyncConflict.user_id == user_id).first())

        record_id = existing.record_id
        if existing.table_name == "dashboards":
            record_id = canonical_dashboard_id(record_id)

        applied = False
        if choice == "device":
            if check is not None:
                check(s, existing)
            device_value = existing.device_value or {}
            if isinstance(device_value, dict) and device_value and existing.record_id:
                import sync_core
                device_value = sync_core.with_currency(
                    existing.table_name, device_value, existing.server_value or {})
                try:
                    rates = sync_core._get_user_rates(user_id)
                except Exception:
                    from utils import get_rates
                    rates = get_rates({})
                known, extra = sync_core.split_unknown_fields(
                    existing.table_name, device_value)
                clean, errors = sync_core.validate_fields(
                    existing.table_name, known, rates=rates,
                    taxonomy=known_taxonomy(user_id, s))
                clean.update(extra)
                if errors:
                    # Do not let a dashboard claim survive invalid definition
                    # or scope data; the transaction context rolls back the
                    # claim when this error escapes.
                    raise ValueError("; ".join(errors))
                target = (s.query(_SYNC_MODELS[existing.table_name])
                          .filter_by(id=record_id, user_id=user_id).first())
                if target is not None:  # raises, so that the conflict stays open
                    sync_core.check_managed_entry(
                        s, existing.table_name, target, clean)
                    # The device value can leave out the currency or the day
                    # of the record, and validate_fields does not know them.
                    sync_core._recompute_derived_eur(
                        existing.table_name, clean, rates, existing=target)
                    if existing.table_name == "holdings":
                        sync_core.scale_holding_lots(s, target, clean)
                try:
                    applied = _apply_record_fields_in_session(
                        s, user_id, existing.table_name, record_id, clean)
                except sync_core.ExtraFieldsError:
                    raise  # columns are already set: roll back, keep the conflict
                except ValueError:
                    if existing.table_name == "dashboards":
                        raise
                    applied = False
                if applied and session is None:
                    bump_data_revision(user_id, session=s)
        log_audit(s, user_id, "UPDATE", "sync_conflicts", conflict_id,
                  {"resolved": True, "choice": choice})
        return {"resolved": True, "applied": applied, "choice": choice}

