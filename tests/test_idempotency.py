"""Slice 5D-0 — unit tests for the shared durable-idempotency engine.

services/idempotency.py is the extracted claim/replay/store/release
orchestration that receipt/budget/dashboard/bank-import commands previously
hand-rolled x4 over db._claim_idempotency. These tests pin the ENGINE
itself — both claim modes, the decode/UNKNOWN classification, the release
policies, the hash parameterization and the typed-conflict path — against
the real hermetic db (tests/conftest.py forces a throwaway DB_PATH) using
stand-in typed errors; the four consuming modules' own suites pin their
wire contracts (error classes, messages, hash compositions) unchanged.

Hardening pins (rework slice): session factories that would silently never
commit SEPARATE_TXN claims are rejected at construction (R1); external
release on a CALLER_TXN engine is refused, never a silent delete of a
committed claim (R2); each migrated module's request-hash composition is
frozen with a hardcoded digest so encoder drift cannot orphan stored
claims; store-failure leaves the claim a typed UNKNOWN; a failed claim
COMMIT propagates raw (it sits outside the db-outcome mapping).
"""

import contextlib
import json
from datetime import date

import pytest

import db
from auth import hash_password
from services import bank_import_commands as bic
from services import budget_commands as bc
from services import dashboard_commands as dc
from services import receipt_commands as rc
from services.idempotency import (ChangedOutcome, ClaimMode, ErrorMap,
                                  IdempotencyEngine, ReleasePolicy,
                                  canonical_request_hash, run_idempotent,
                                  store_result_on_marker)


class EngineConflict(Exception):
    """Stand-in typed conflict (module engines supply their own classes)."""


class EngineInvalid(Exception):
    """Stand-in typed invalid-key error."""


class EngineUnknown(Exception):
    """Stand-in typed unknown-outcome error."""


def _errors(on_unknown=EngineUnknown) -> ErrorMap:
    return ErrorMap(
        on_conflict=lambda exc: EngineConflict(str(exc)),
        on_invalid=lambda exc: EngineInvalid(str(exc)),
        on_unknown=(lambda exc: EngineUnknown(str(exc)))
        if on_unknown is not None else None)


def _engine(operation: str = "test.op", *, mode: ClaimMode = ClaimMode.SEPARATE_TXN,
            policy: ReleasePolicy = ReleasePolicy.RELEASE_ON_FAILURE,
            allow_nan: bool = False, errors: ErrorMap | None = None
            ) -> IdempotencyEngine:
    from db import get_session
    return IdempotencyEngine(
        operation=operation, errors=errors or _errors(), mode=mode,
        release_policy=policy, hash_allow_nan=allow_nan,
        session_factory=(get_session
                         if mode is ClaimMode.SEPARATE_TXN else None))


def _engine_with(factory, operation: str = "test.op.factory", *,
                 allow_custom: bool = False) -> IdempotencyEngine:
    """SEPARATE_TXN engine around an explicit session_factory (R1 tests)."""
    return IdempotencyEngine(
        operation=operation, errors=_errors(), mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE,
        hash_allow_nan=False, session_factory=factory,
        allow_custom_session_factory=allow_custom)


def _plain_sessionmaker_factory():
    """The audited trap (dashboard/bank-import caller-session pattern used
    as an engine factory): its context-manager exit closes WITHOUT
    committing, so SEPARATE_TXN claims would silently never persist."""
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


@contextlib.contextmanager
def _custom_committing_session():
    """A genuinely custom factory that (like db.get_session) commits on
    clean exit — permitted ONLY via the explicit opt-out."""
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _user(suffix: str) -> int:
    username = f"idempotency_engine_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _claim_response(user_id: int, operation: str, key: str) -> str | None:
    """Fresh-session read of a durable claim row (None = no claim)."""
    with db.get_session() as session:
        row = session.query(db.MutationIdempotency).filter(
            db.MutationIdempotency.actor_id == int(user_id),
            db.MutationIdempotency.operation == operation,
            db.MutationIdempotency.key == key,
        ).one_or_none()
        return None if row is None else row.response_json


# ── hash composition ──────────────────────────────────────────────────────────

def test_canonical_hash_is_order_insensitive_canonical_json():
    assert (canonical_request_hash({"a": 1, "b": 2})
            == canonical_request_hash({"b": 2, "a": 1}))
    expected = canonical_request_hash({"a": 1, "b": [1, {"z": None}]})
    assert len(expected) == 64  # sha256 hex digest


def test_hash_allow_nan_parameterization():
    payload = {"amount": float("nan")}
    # receipts/budgets composition: non-finite must be rejected, not hashed
    with pytest.raises(ValueError):
        canonical_request_hash(payload, allow_nan=False)
    # dashboards/import composition: json default
    assert len(canonical_request_hash(payload)) == 64
    with pytest.raises(ValueError):
        _engine(allow_nan=False).request_hash(payload)
    assert _engine(allow_nan=True).request_hash(payload) \
        == canonical_request_hash(payload)


def test_consuming_modules_delegate_their_exact_hash_compositions():
    """The hash is part of each endpoint's stored identity — the delegation
    must be byte-identical to the former hand-rolled compositions."""
    payload = {"b": 1, "a": [1, 2, {"z": None}], "unicode": "ä"}
    assert rc.request_hash(payload) \
        == canonical_request_hash(payload, allow_nan=False)
    assert bc.request_hash(payload) \
        == canonical_request_hash(payload, allow_nan=False)
    assert dc._request_hash(payload) == canonical_request_hash(payload)
    assert bic._request_hash(payload) == canonical_request_hash(payload)


# ── SEPARATE_TXN mode (receipts/budgets) ─────────────────────────────────────

def test_separate_txn_claim_store_replay_and_conflict():
    db.init_db()
    user_id = _user("sep")
    operation = "test.op.sep"
    eng = _engine(operation=operation)
    req_hash = eng.request_hash({"x": 1})
    try:
        marker, replay = eng.claim(user_id, "key-1", req_hash)
        assert marker is not None
        assert replay is None
        # claim-first: the claim committed in its OWN transaction, before
        # any write happened (fresh session sees the default "{}" payload).
        assert _claim_response(user_id, operation, "key-1") == "{}"

        eng.store_result(user_id, "key-1", req_hash,
                         {"changed": True, "revision": 7,
                          "affected_ids": ["a"]})
        stored = {"affected_ids": ["a"], "changed": True, "revision": 7}
        # exact retry replays the committed result, on both claim+lookup
        _marker, replay = eng.claim(user_id, "key-1", req_hash)
        assert replay == stored
        assert eng.lookup_committed(user_id, "key-1", req_hash) == stored

        # key reuse with a different payload → typed conflict
        other = eng.request_hash({"x": 2})
        with pytest.raises(EngineConflict):
            eng.claim(user_id, "key-1", other)
        with pytest.raises(EngineConflict):
            eng.lookup_committed(user_id, "key-1", other)
    finally:
        db.delete_user_account(user_id)


def test_operation_scopes_are_independent():
    db.init_db()
    user_id = _user("scopes")
    eng_a = _engine(operation="test.op.a")
    eng_b = _engine(operation="test.op.b")
    req_hash = eng_a.request_hash({"same": "payload"})
    try:
        assert eng_a.claim(user_id, "shared-key", req_hash)[0] is not None
        # the same key under a different operation scope is a DIFFERENT claim
        assert eng_b.claim(user_id, "shared-key", req_hash)[0] is not None
        assert _claim_response(user_id, "test.op.a", "shared-key") == "{}"
        assert _claim_response(user_id, "test.op.b", "shared-key") == "{}"
    finally:
        db.delete_user_account(user_id)


# ── decode / UNKNOWN classification ──────────────────────────────────────────

def test_decode_stored_happy_paths():
    eng = _engine()
    assert eng.decode_stored(
        {"changed": True, "revision": 3, "affected_ids": ["1", "2"]}
    ) == ChangedOutcome(True, 3, ("1", "2"))
    assert eng.decode_stored(
        {"changed": False, "revision": None, "affected_ids": []}
    ) == ChangedOutcome(False, None, ())
    # cache-tolerant coercions: numeric ids stringify, revision stringifies
    assert eng.decode_stored(
        {"changed": True, "revision": "4", "affected_ids": [7]}
    ) == ChangedOutcome(True, 4, ("7",))


def test_decode_stored_malformed_is_unknown():
    eng = _engine()
    for bad in (None, 42, "x", [], {"affected_ids": []},
                {"changed": 1, "affected_ids": []}, {"changed": True},
                {"changed": True, "affected_ids": "no"}):
        with pytest.raises(EngineUnknown) as err:
            eng.decode_stored(bad)
        assert err.value.__cause__ is None  # shape miss: no chained cause
    with pytest.raises(EngineUnknown) as err:
        eng.decode_stored({"changed": True, "revision": "x",
                           "affected_ids": []})
    assert isinstance(err.value.__cause__, ValueError)
    with pytest.raises(EngineUnknown) as err:
        eng.decode_stored({"changed": True, "revision": object(),
                           "affected_ids": []})
    assert isinstance(err.value.__cause__, TypeError)


def test_decode_stored_requires_an_unknown_factory():
    eng = _engine(errors=_errors(on_unknown=None))
    with pytest.raises(RuntimeError, match="on_unknown"):
        eng.decode_stored({})


def test_lookup_maps_garbage_stored_result_by_error_map():
    db.init_db()
    user_id = _user("garbage")
    operation = "test.op.garbage"
    req_hash = canonical_request_hash({"g": 1})
    try:
        with db.get_session() as session:
            session.add(db.MutationIdempotency(
                actor_id=user_id, operation=operation, key="garbage",
                request_hash=req_hash, response_json="not-json{"))
        # engine WITH an on_unknown factory → typed UNKNOWN
        with pytest.raises(EngineUnknown):
            _engine(operation=operation).lookup_committed(
                user_id, "garbage", req_hash)
        # engine WITHOUT one (dashboard/import semantics) → RuntimeError raw
        with pytest.raises(RuntimeError):
            _engine(operation=operation,
                    errors=_errors(on_unknown=None)).lookup_committed(
                user_id, "garbage", req_hash)
    finally:
        db.delete_user_account(user_id)


def test_lookup_maps_invalid_key():
    # ord(' ') < 33 → db key normalization rejects it (ValueError path)
    with pytest.raises(EngineInvalid):
        _engine().lookup_committed(1, "a b", "h")


# ── CALLER_TXN mode (dashboards/bank-import) ─────────────────────────────────

def test_caller_txn_claim_commits_and_rolls_back_with_the_caller():
    db.init_db()
    user_id = _user("caller")
    operation = "test.op.caller"
    eng = _engine(operation=operation, mode=ClaimMode.CALLER_TXN,
                  policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    req_hash = eng.request_hash({"y": 1})
    session = factory()
    try:
        # no key supplied → nothing claimed
        assert eng.claim_on_session(session, user_id, None, req_hash) \
            == (None, None)

        marker, replay = eng.claim_on_session(session, user_id, "ck",
                                              req_hash)
        assert marker is not None
        assert replay is None
        # crash window: rollback removes the claim — the transaction IS the
        # arbitration, there is nothing to release
        session.rollback()
        assert _claim_response(user_id, operation, "ck") is None

        marker, replay = eng.claim_on_session(session, user_id, "ck",
                                              req_hash)
        store_result_on_marker(
            marker, {"changed": False, "revision": None, "affected_ids": []})
        session.commit()
        assert json.loads(_claim_response(user_id, operation, "ck")) == {
            "affected_ids": [], "changed": False, "revision": None}
    finally:
        session.close()

    session2 = factory()
    try:
        # committed replay on a fresh session
        _marker, replay = eng.claim_on_session(session2, user_id, "ck",
                                               req_hash)
        assert replay == {"affected_ids": [], "changed": False,
                          "revision": None}
        # key reuse with a different payload → typed conflict
        with pytest.raises(EngineConflict):
            eng.claim_on_session(session2, user_id, "ck",
                                 eng.request_hash({"y": 2}))
    finally:
        session2.close()

    # NEVER_RELEASE_ON_UNKNOWN: release_on_failure is a policy no-op
    assert eng.release_on_failure(user_id, "ck") is False
    assert _claim_response(user_id, operation, "ck") is not None

    # invalid key → typed invalid
    with pytest.raises(EngineInvalid):
        eng.claim_on_session(session2, user_id, "a b", req_hash)


# ── release policy ────────────────────────────────────────────────────────────

def test_release_on_failure_releases_the_claim():
    db.init_db()
    user_id = _user("release")
    operation = "test.op.release"
    eng = _engine(operation=operation)
    req_hash = eng.request_hash({"z": 1})
    try:
        eng.claim(user_id, "rk", req_hash)
        assert _claim_response(user_id, operation, "rk") == "{}"
        assert eng.release_on_failure(user_id, "rk") is True
        assert _claim_response(user_id, operation, "rk") is None
    finally:
        db.delete_user_account(user_id)


def test_never_release_policy_never_touches_the_claim():
    db.init_db()
    user_id = _user("keep")
    operation = "test.op.keep"
    eng = _engine(operation=operation, mode=ClaimMode.CALLER_TXN,
                  policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)
    req_hash = canonical_request_hash({"k": 1})
    try:
        with db.get_session() as session:
            session.add(db.MutationIdempotency(
                actor_id=user_id, operation=operation, key="kk",
                request_hash=req_hash, response_json="{}"))
        assert eng.release_on_failure(user_id, "kk") is False
        assert _claim_response(user_id, operation, "kk") == "{}"
    finally:
        db.delete_user_account(user_id)


# ── mode / session-factory guards ─────────────────────────────────────────────

def test_mode_and_session_factory_guards():
    separate = _engine(operation="test.op.guard.sep")
    caller = _engine(operation="test.op.guard.caller",
                     mode=ClaimMode.CALLER_TXN,
                     policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)
    with pytest.raises(RuntimeError, match="SEPARATE_TXN"):
        caller.claim(1, "k", "h")
    with pytest.raises(RuntimeError, match="CALLER_TXN"):
        separate.claim_on_session(None, 1, "k", "h")
    with pytest.raises(RuntimeError, match="SEPARATE_TXN"):
        caller.store_result(1, "k", "h", {})
    factoryless = IdempotencyEngine(
        operation="test.op.guard.nofactory", errors=_errors(),
        mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE)
    with pytest.raises(RuntimeError, match="session_factory"):
        factoryless.claim(1, "k", "h")


def test_store_result_on_marker_ignores_missing_marker():
    assert store_result_on_marker(None, {"a": 1}) is None


# ── R1: session-factory hardening (silent idempotency death) ─────────────────

def test_plain_sessionmaker_factory_is_rejected_at_construction():
    """A plain sessionmaker factory never commits on context-manager exit:
    every claim would silently fail to persist and every retry would
    re-execute the write. It must fail LOUD at engine construction —
    never silently at claim time."""
    db.init_db()
    for factory in (_plain_sessionmaker_factory,  # def wrapper → Session
                    lambda: _plain_sessionmaker_factory()):
        with pytest.raises(RuntimeError, match="session_factory") as err:
            _engine_with(factory)
        # the message names the auto-commit trap, not just a type mismatch
        assert "commit" in str(err.value)
    # the bare sessionmaker instance (callable → Session) is equally loud
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    with pytest.raises(RuntimeError, match="session_factory"):
        _engine_with(sessionmaker(bind=get_engine(), expire_on_commit=False))


def test_db_get_session_and_thin_wrappers_are_accepted():
    """The sanctioned configuration set: db.get_session itself, and thin
    factories whose invocation IS db.get_session() — exactly what the
    shipped receipt/budget engines use — construct without any opt-out."""
    db.init_db()
    _engine_with(db.get_session, operation="test.op.factory.direct")
    _engine_with(rc._session_factory, operation="test.op.factory.rc")
    _engine_with(bc._session_factory, operation="test.op.factory.bc")
    _engine_with(lambda: db.get_session(), operation="test.op.factory.lmb")


def test_allow_custom_session_factory_opt_out_runs_end_to_end():
    """The documented escape hatch: an explicitly-passed custom factory is
    permitted (and must then commit on clean exit itself — it really
    persists claims end-to-end), while the same factory without the
    opt-out stays loud."""
    db.init_db()
    user_id = _user("optout")
    operation = "test.op.optout"
    with pytest.raises(RuntimeError, match="session_factory"):
        _engine_with(_custom_committing_session, operation=operation)
    eng = _engine_with(_custom_committing_session, operation=operation,
                       allow_custom=True)
    req_hash = eng.request_hash({"oo": 1})
    try:
        marker, replay = eng.claim(user_id, "ook", req_hash)
        assert marker is not None and replay is None
        # the custom factory really committed the claim on clean exit
        assert _claim_response(user_id, operation, "ook") == "{}"
        assert eng.release_on_failure(user_id, "ook") is True
        assert _claim_response(user_id, operation, "ook") is None
    finally:
        db.delete_user_account(user_id)


# ── R2: CALLER_TXN external release is refused, never a silent delete ────────

def test_caller_txn_external_release_is_refused_claim_and_result_survive():
    """R2: under CALLER_TXN the caller's transaction already arbitrated the
    outcome — an external release must NEVER delete a committed claim +
    stored result (the audited CALLER_TXN x RELEASE_ON_FAILURE duplicate
    write). Both release entry points refuse loudly and the committed
    state stays intact."""
    db.init_db()
    user_id = _user("callerrel")
    operation = "test.op.callerrel"
    eng = _engine(operation=operation, mode=ClaimMode.CALLER_TXN)
    req_hash = eng.request_hash({"cr": 1})
    try:
        with db.get_session() as session:
            marker, replay = eng.claim_on_session(session, user_id, "crk",
                                                  req_hash)
            assert marker is not None and replay is None
            store_result_on_marker(
                marker, {"changed": True, "revision": 3,
                         "affected_ids": ["x"]})
            session.commit()  # owning transaction committed claim + result

        with pytest.raises(RuntimeError, match="CALLER_TXN"):
            eng.release_claim(user_id, "crk")
        with pytest.raises(RuntimeError, match="CALLER_TXN"):
            eng.release_on_failure(user_id, "crk")

        # the committed claim + stored result are INTACT (probed duplicate
        # write is now impossible): the exact retry still replays
        assert eng.lookup_committed(user_id, "crk", req_hash) == {
            "affected_ids": ["x"], "changed": True, "revision": 3}
    finally:
        db.delete_user_account(user_id)


# ── digest pins: each migrated module's stored identity, frozen ──────────────

def test_hash_composition_digests_are_pinned_per_module():
    """One hardcoded digest per migrated composition, computed from the
    real engine. The composition is part of an endpoint's stored identity:
    ANY encoder drift here would orphan every stored claim (all retries
    would 409-conflict instead of replaying)."""
    receipts = {
        "items": [
            {"date": date(2026, 9, 6), "description": "Oat milk",
             "amount": 1.99, "currency": "EUR", "category": "Groceries",
             "subcategory": ""},
        ],
        "source_total": 1.99,
        "override_total_mismatch": False,
    }
    budget_upsert = {"year": 2026, "month": 9, "category": "Groceries",
                     "subcategory": "", "amount": 120.5, "currency": "EUR"}
    budget_delete = {"budget_id": 17}
    budget_overall = {"amount": 900, "currency": "EUR"}
    dash_create = {"name": "Spending", "scope": "user",
                   "definition_json": {"widget": "spend_by_category",
                                       "days": 30},
                   "definition_version": 1, "is_default": False}
    dash_update = {"dashboard_id": "8f3c1d2e4a5b6c7d",
                   "fields": {"name": "Renamed"}}
    dash_delete = {"dashboard_id": "8f3c1d2e4a5b6c7d"}
    import_apply = {"rows": [
        {"date": date(2026, 9, 1), "description": "Coffee", "amount": -3.4,
         "currency": None, "category": None, "subcategory": None}],
        "statement_currency": "EUR"}

    # receipts/budgets: allow_nan=False composition
    assert rc.request_hash(receipts) \
        == "9f3f2e03abdd07fd32e5e174a3825fca7db57c01f583b3b50615321f86c14026"
    assert bc.request_hash(budget_upsert) \
        == "620089f9ca41bf9c8e485ff69faa31f7676b609876404145971ec49266a57d3d"
    assert bc.request_hash(budget_delete) \
        == "1b9d73df486741c1353ee198b0e554a41cdb08907110b69df78bfa38de962af7"
    assert bc.request_hash(budget_overall) \
        == "b5239b7188badbdb40c90781d69253abf5da6b2e4a49ec89c4e024a03b9776c9"
    # dashboards/import: json-default composition
    assert dc._request_hash(dash_create) \
        == "90d5fe2e04a5bc61ef558ba9aa0777d7c5e2d96ff5833fe3464a0621088a0407"
    assert dc._request_hash(dash_update) \
        == "fae466ba665e5f78a5c1fec3963c38b72b3b2230223eb040c95f11f6826b98e3"
    assert dc._request_hash(dash_delete) \
        == "5a93c9ed041f85acbfff719a02cd564b06ec6a2a64062d1297d5f709f9fd262a"
    assert bic._request_hash(import_apply) \
        == "0250ea6184f23fc045a389ab3a309118787e9e32ebf5134a1ee4bfef36362685"


# ── failure windows: store crash → typed UNKNOWN; commit crash → raw ─────────

def test_separate_txn_store_failure_leaves_claim_unknown(monkeypatch):
    """store_result runs in its own transaction: a crash there leaves the
    committed claim with the '{}' payload, and the next same-key attempt
    routes to the typed UNKNOWN outcome — never a fabricated success."""
    db.init_db()
    user_id = _user("storefail")
    operation = "test.op.storefail"
    eng = _engine(operation=operation)
    req_hash = eng.request_hash({"sf": 1})
    try:
        eng.claim(user_id, "sfk", req_hash)
        assert _claim_response(user_id, operation, "sfk") == "{}"

        with monkeypatch.context() as m:
            def _store_txn_boom(*_args, **_kwargs):
                raise RuntimeError("store transaction crashed")
            m.setattr(db, "_claim_idempotency", _store_txn_boom)
            # the store crash propagates raw (it is not a db idempotency
            # outcome); the store transaction rolls back
            with pytest.raises(RuntimeError, match="crashed"):
                eng.store_result(user_id, "sfk", req_hash,
                                 {"changed": True, "revision": 1,
                                  "affected_ids": ["a"]})
        # the claim payload is STILL the committed '{}'
        assert _claim_response(user_id, operation, "sfk") == "{}"

        # next same-key attempt: db decodes '{}' to an empty dict and the
        # ENGINE's decode routes it to the typed UNKNOWN
        _marker, replay = eng.claim(user_id, "sfk", req_hash)
        assert replay == {}
        with pytest.raises(EngineUnknown):
            eng.decode_stored(replay)
        raw = eng.lookup_committed(user_id, "sfk", req_hash)
        assert raw == {}
        with pytest.raises(EngineUnknown):
            eng.decode_stored(raw)
    finally:
        db.delete_user_account(user_id)


def test_claim_commit_failure_propagates_raw(monkeypatch):
    """Documented delta from the old mapped region: the claim transaction's
    COMMIT happens in db.get_session's context-manager exit — OUTSIDE the
    db-outcome mapping — so an infrastructure commit failure propagates RAW
    (not as a typed idempotency outcome) and persists nothing."""
    db.init_db()
    user_id = _user("commitfail")
    operation = "test.op.commitfail"
    eng = _engine(operation=operation)
    req_hash = eng.request_hash({"cf": 1})
    try:
        from sqlalchemy.orm import Session
        with monkeypatch.context() as m:
            def _commit_boom(self):
                raise RuntimeError("claim commit failed")
            m.setattr(Session, "commit", _commit_boom)
            with pytest.raises(RuntimeError, match="claim commit failed"):
                eng.claim(user_id, "cfk", req_hash)
        # nothing was persisted by the failed claim transaction
        assert _claim_response(user_id, operation, "cfk") is None
        # and the key is claimable again once commits work
        marker, replay = eng.claim(user_id, "cfk", req_hash)
        assert marker is not None and replay is None
    finally:
        db.delete_user_account(user_id)


# ── 5E-0b: run_idempotent's post-commit phase never releases the claim ────────
#
# Backlog #43 (security-auditor probe): run_idempotent's failure path used to
# release the claim on ANY execute exception — including one raised AFTER the
# execute body had committed its write (the probed double-money-write). The
# post-commit law: once a transaction has committed inside the attempt (or
# execute returned), ANY failure — outcome-phase, store_result crash, or a
# post-commit raise inside execute, of ANY origin — must KEEP the claim so the
# same-key retry replays as the typed UNKNOWN instead of re-executing.


def _outcome_passthrough(result):
    """Identity outcome: the result doubles as the cached shape."""
    return result, dict(result)


def test_run_idempotent_post_commit_execute_failure_keeps_claim():
    """RED (backlog #43 probe, helper level): execute COMMITS a write and
    then raises — the failure is post-commit, so the claim must stay
    (result-less) and the same-key retry must replay as typed UNKNOWN,
    never re-execute the already-committed work."""
    db.init_db()
    user_id = _user("pcexec")
    operation = "test.op.pcexec"
    eng = _engine(operation=operation)
    req_hash = eng.request_hash({"pc": 1})
    calls = {"execute": 0, "committed_writes": 0}

    def execute(_validated):
        calls["execute"] += 1
        if calls["execute"] == 1:
            # the "delegate" commits its write, THEN raises (the probed
            # commit-then-raise window)
            with db.get_session() as session:
                session.add(db.MutationIdempotency(
                    actor_id=user_id, operation="test.op.pcexec_side",
                    key="side-write", request_hash="h", response_json="{}"))
            calls["committed_writes"] += 1
            raise RuntimeError("post-commit explosion")
        return {"changed": True, "revision": 1, "affected_ids": ["a"]}

    try:
        with pytest.raises(RuntimeError, match="post-commit"):
            run_idempotent(eng, int(user_id), {"pc": 1}, "pck",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["committed_writes"] == 1     # the write landed exactly once
        # the claim was NOT released by the post-commit failure
        assert _claim_response(user_id, operation, "pck") == "{}"

        # same-key retry: typed UNKNOWN; execute never runs again
        with pytest.raises(EngineUnknown):
            run_idempotent(eng, int(user_id), {"pc": 1}, "pck",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1              # NEVER re-executed
        assert calls["committed_writes"] == 1     # side write exactly once
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_outcome_phase_failure_keeps_claim():
    """A failure in the outcome phase (after a successful execute return) is
    post-commit of a non-store origin: the claim stays and the same-key
    retry replays as typed UNKNOWN — of ANY origin, never releasing."""
    db.init_db()
    user_id = _user("pcout")
    operation = "test.op.pcout"
    eng = _engine(operation=operation)
    calls = {"execute": 0}

    def execute(_validated):
        calls["execute"] += 1
        return {"changed": True, "revision": 2, "affected_ids": ["b"]}

    def outcome(_result):
        raise RuntimeError("outcome explosion")

    try:
        with pytest.raises(RuntimeError, match="outcome"):
            run_idempotent(eng, int(user_id), {"pc": 2}, "pok",
                           execute=execute, outcome=outcome)
        assert calls["execute"] == 1
        assert _claim_response(user_id, operation, "pok") == "{}"
        with pytest.raises(EngineUnknown):
            run_idempotent(eng, int(user_id), {"pc": 2}, "pok",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1              # NEVER re-executed
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_store_failure_keeps_claim_and_replays_unknown(
        monkeypatch):
    """A store_result crash after a successful execute is post-commit: the
    claim stays result-less ('{}') and the same-key retry gets the typed
    UNKNOWN — never a fabricated success, never a re-execution."""
    db.init_db()
    user_id = _user("pcstore")
    operation = "test.op.pcstore"
    eng = _engine(operation=operation)
    calls = {"execute": 0, "store": 0}

    def execute(_validated):
        calls["execute"] += 1
        return {"changed": False, "revision": None, "affected_ids": []}

    def exploding_store(_self, *_args, **_kwargs):
        calls["store"] += 1
        raise RuntimeError("store explosion")

    monkeypatch.setattr(IdempotencyEngine, "store_result", exploding_store)
    try:
        with pytest.raises(RuntimeError, match="store"):
            run_idempotent(eng, int(user_id), {"pc": 3}, "psk",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1 and calls["store"] == 1
        assert _claim_response(user_id, operation, "psk") == "{}"
        monkeypatch.undo()
        with pytest.raises(EngineUnknown):
            run_idempotent(eng, int(user_id), {"pc": 3}, "psk",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1              # NEVER re-executed
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_pre_commit_failure_releases_claim():
    """R3 equivalence at helper level: an execute failure with NO committed
    transaction (validation/guard/in-transaction bump class) keeps today's
    release-on-failure semantics — the claim is given back and the same-key
    retry re-executes cleanly."""
    db.init_db()
    user_id = _user("pcpre")
    operation = "test.op.pcpre"
    eng = _engine(operation=operation)
    calls = {"execute": 0}

    def execute(_validated):
        calls["execute"] += 1
        if calls["execute"] == 1:
            raise RuntimeError("pre-commit explosion")
        return {"changed": True, "revision": 3, "affected_ids": ["c"]}

    try:
        with pytest.raises(RuntimeError, match="pre-commit"):
            run_idempotent(eng, int(user_id), {"pc": 4}, "ppk",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1
        # release-on-failure: the claim is GONE
        assert _claim_response(user_id, operation, "ppk") is None
        # the same-key retry re-executes and succeeds
        replayed = run_idempotent(eng, int(user_id), {"pc": 4}, "ppk",
                                  execute=execute, outcome=_outcome_passthrough)
        assert replayed == {"changed": True, "revision": 3,
                            "affected_ids": ["c"]}
        assert calls["execute"] == 2
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_flushed_then_rolled_back_failure_releases_claim():
    """R3 mechanism pin (5A-2 in-txn bump class): the execute body FLUSHES
    ORM writes and then rolls back (a later in-transaction step fails) —
    the flushed-but-uncommitted write is demoted by the guard's rollback
    handshake, so the claim is released and the same-key retry
    re-executes cleanly."""
    db.init_db()
    user_id = _user("pcflush")
    operation = "test.op.pcflush"
    eng = _engine(operation=operation)
    calls = {"execute": 0}

    def execute(_validated):
        calls["execute"] += 1
        if calls["execute"] == 1:
            with db.get_session() as session:
                session.add(db.MutationIdempotency(
                    actor_id=user_id, operation="test.op.pcflush_side",
                    key="flush-write", request_hash="h", response_json="{}"))
                session.flush()              # the write-carrying flush...
                raise RuntimeError("in-txn explosion")   # ...rolled back
        return {"changed": True, "revision": 6, "affected_ids": ["f"]}

    try:
        with pytest.raises(RuntimeError, match="in-txn"):
            run_idempotent(eng, int(user_id), {"pc": 9}, "pfl",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1
        # the write rolled back AND the claim was RELEASED
        assert _claim_response(user_id, operation, "pfl") is None
        with db.get_session() as session:
            assert session.query(db.MutationIdempotency).filter_by(
                actor_id=user_id,
                operation="test.op.pcflush_side").one_or_none() is None
        replayed = run_idempotent(eng, int(user_id), {"pc": 9}, "pfl",
                                  execute=execute, outcome=_outcome_passthrough)
        assert replayed == {"changed": True, "revision": 6,
                            "affected_ids": ["f"]}
        assert calls["execute"] == 2
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_validation_failure_leaves_key_reusable():
    """validate() runs BEFORE the claim: a rejected input never claims and
    never releases, so the same key stays reusable with a different payload."""
    db.init_db()
    user_id = _user("pcval")
    operation = "test.op.pcval"
    eng = _engine(operation=operation)

    def validate():
        raise ValueError("rejected input")

    def execute(_validated):
        return {"changed": True, "revision": 4, "affected_ids": ["d"]}

    try:
        with pytest.raises(ValueError, match="rejected"):
            run_idempotent(eng, int(user_id), {"pc": 5}, "pvk",
                           execute=execute, outcome=_outcome_passthrough,
                           validate=validate)
        # no claim was created for the rejected attempt
        assert _claim_response(user_id, operation, "pvk") is None
        # the SAME key is reusable with a different payload (no conflict)
        result = run_idempotent(eng, int(user_id), {"pc": 6}, "pvk",
                                execute=execute, outcome=_outcome_passthrough)
        assert result == {"changed": True, "revision": 4,
                          "affected_ids": ["d"]}
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_foreign_write_session_commit_trips_guard():
    """(a) The write-commit tripwire is CLASS-level: a write-carrying ORM
    session from a FOREIGN session factory (a plain sessionmaker product,
    NOT db.get_session) latches the guard while execute runs, so a
    post-commit raise keeps the claim — the retry replays UNKNOWN."""
    db.init_db()
    user_id = _user("pcforeign")
    operation = "test.op.pcforeign"
    eng = _engine(operation=operation)
    calls = {"execute": 0, "foreign_writes": 0}

    def execute(_validated):
        calls["execute"] += 1
        if calls["execute"] == 1:
            from db import get_engine
            from sqlalchemy.orm import sessionmaker
            foreign = sessionmaker(bind=get_engine(),
                                   expire_on_commit=False)()
            try:
                foreign.add(db.MutationIdempotency(
                    actor_id=user_id, operation="test.op.pcforeign_side",
                    key="foreign-write", request_hash="h",
                    response_json="{}"))
                foreign.commit()          # WRITE-CARRYING foreign commit
                calls["foreign_writes"] += 1
            finally:
                foreign.close()
            raise RuntimeError("post-commit explosion")
        return {"changed": True, "revision": 5, "affected_ids": ["e"]}

    try:
        with pytest.raises(RuntimeError, match="post-commit"):
            run_idempotent(eng, int(user_id), {"pc": 7}, "pfk",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["foreign_writes"] == 1
        # LATCHED: the claim was NOT released by the post-commit failure
        assert _claim_response(user_id, operation, "pfk") == "{}"
        with pytest.raises(EngineUnknown):
            run_idempotent(eng, int(user_id), {"pc": 7}, "pfk",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 1              # NEVER re-executed
    finally:
        db.delete_user_account(user_id)


def test_run_idempotent_core_engine_begin_commit_does_not_trip_guard():
    """(b) Blind-spot boundary pin: Core/raw ``engine.begin()`` commits fire
    NO ORM Session event, so the guard does NOT latch — a post-commit
    failure after a Core-only write stays release-eligible (the retry
    re-executes). This asserts the CURRENT latent behavior; the
    _PostCommitGuard docstring declares Core-only money writes a FORBIDDEN
    delegate pattern — if this pin ever flips, the tripwire semantics (or a
    delegate) drifted across the documented boundary."""
    db.init_db()
    user_id = _user("pccore")
    operation = "test.op.pccore"
    eng = _engine(operation=operation)
    calls = {"execute": 0}

    def execute(_validated):
        calls["execute"] += 1
        from db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as conn:
            conn.execute(text(
                "CREATE TABLE IF NOT EXISTS core_probe_5e0b (id INTEGER)"))
            conn.execute(text(
                "INSERT INTO core_probe_5e0b (id) VALUES (1)"))
        raise RuntimeError("post-core-commit explosion")

    try:
        with pytest.raises(RuntimeError, match="core-commit explosion"):
            run_idempotent(eng, int(user_id), {"pc": 8}, "pcore",
                           execute=execute, outcome=_outcome_passthrough)
        # NOT latched (the documented Core blind spot): the claim was
        # released and the same-key retry re-executes
        assert _claim_response(user_id, operation, "pcore") is None
        with pytest.raises(RuntimeError, match="core-commit explosion"):
            run_idempotent(eng, int(user_id), {"pc": 8}, "pcore",
                           execute=execute, outcome=_outcome_passthrough)
        assert calls["execute"] == 2              # re-executed (release path)
    finally:
        from db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS core_probe_5e0b"))
        db.delete_user_account(user_id)
