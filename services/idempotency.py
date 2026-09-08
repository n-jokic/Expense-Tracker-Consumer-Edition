"""services/idempotency.py — the ONE shared durable-idempotency engine.

db._claim_idempotency owns the row-level claim/replay/conflict mechanics
(Shared mutation_idempotency table, one durable row per
actor/operation/key, cached-response replay, unique-scope arbitration);
until slice 5D-0 every service that used it hand-rolled the same
orchestration around it (pre-validation replay → claim → decode → write →
store/release). This module is that orchestration, extracted ONCE and
parameterized by the only real variances between the former copies:

* **operation scope + payload-hash composition** — canonical-JSON sha256;
  receipts/budgets hash with ``allow_nan=False`` (a non-finite amount must
  be rejected, never hashed), dashboards/import use the json default. The
  composition is part of an endpoint's stored identity: an exact retry
  must produce the SAME digest forever.
* **claim mode** — SEPARATE_TXN (receipts/budgets: the claim commits in
  its own transaction BEFORE the write, so the write can release it on
  failure) vs CALLER_TXN (dashboards/import: the claim is made on a
  session the CALLER owns and commits (or rolls back) together with the
  write — the transaction itself is the arbitration).
* **typed-error factory** — each service keeps ITS OWN public exception
  classes and wire details (ErrorMap); the engine only maps the db-level
  outcomes (IdempotencyConflict / ValueError / RuntimeError) onto them.
  ``on_unknown=None`` keeps the RuntimeError raw (dashboard/import
  semantics).
* **decode/replay semantics** — decode_stored validates the shared
  ``{"changed", "revision", "affected_ids"}`` cache shape and routes
  anything malformed to the configured UNKNOWN error (never a fabricated
  success); services with richer cached payloads (dashboards) keep their
  own decoder.
* **release policy** — RELEASE_ON_FAILURE (receipts/budgets: the write is
  idempotent-by-scope or all-or-nothing, so a failed attempt gives the key
  back) vs NEVER_RELEASE_ON_UNKNOWN (a crash-window claim stays claimed;
  only the owning transaction can remove it — enforced: an external
  release on a CALLER_TXN engine is refused, never silently performed).
  Since 5E-0b, RELEASE_ON_FAILURE applies ONLY to PRE-commit failures:
  run_idempotent latches the POST-COMMIT phase (the first WRITE-CARRYING
  transaction any execute body commits, or its successful return — see
  _PostCommitGuard) and a failure past that latch never releases — the
  retry replays as UNKNOWN, never re-executes.

db.run_expense_mutation stays untouched (db-level, different shape). Law:
service-owned writes — the engine only ever persists through the existing
db helpers; handlers never see sessions or db internals.
"""

from __future__ import annotations

import contextlib
import enum
import hashlib
import json
import threading
from dataclasses import dataclass
from typing import Callable


class ClaimMode(enum.Enum):
    """Where the durable claim lives relative to the command's write."""

    SEPARATE_TXN = "separate_txn"  # claim commits alone, BEFORE the write
    CALLER_TXN = "caller_txn"      # claim rides the caller's session/txn


class ReleasePolicy(enum.Enum):
    """What happens to a durable claim when the write after it fails."""

    RELEASE_ON_FAILURE = "release_on_failure"  # receipts/budgets
    NEVER_RELEASE_ON_UNKNOWN = "never_release"  # crash-window claims stay


@dataclass(frozen=True)
class ErrorMap:
    """Typed-error factory: db-level idempotency outcomes → service errors.

    ``on_conflict`` receives db.IdempotencyConflict, ``on_invalid`` the
    key/operation-normalization ValueError and ``on_unknown`` the
    RuntimeError db's stored-result decoder raises for garbage. The last
    may be None, which lets that RuntimeError propagate raw (the
    dashboard/import choice).
    """

    on_conflict: Callable[[Exception], Exception]
    on_invalid: Callable[[Exception], Exception]
    on_unknown: Callable[[Exception], Exception] | None = None


@dataclass(frozen=True)
class ChangedOutcome:
    """Decoded ``{"changed", "revision", "affected_ids"}`` cached result."""

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]


def canonical_request_hash(payload: dict, *, allow_nan: bool = True) -> str:
    """Stable hash over a logical request payload (canonical JSON, sha256).

    ``allow_nan=False`` is the receipts/budgets composition; dashboards/
    import use the json default. Same input → same digest forever.
    """
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                         default=str, allow_nan=allow_nan)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def encode_stored_result(cache: dict) -> str:
    """Canonical response_json for a cached command result (sorted keys)."""
    return json.dumps(cache, sort_keys=True, default=str)


def store_result_on_marker(marker, cache: dict) -> None:
    """CALLER_TXN store: attach the replayable result snapshot to the claim
    pre-commit (no-op when no key was claimed)."""
    if marker is None:
        return
    marker.response_json = encode_stored_result(cache)


class _PostCommitGuard:
    """Latches the moment a run_idempotent attempt enters the POST-COMMIT
    phase — the phase in which a failure has an UNKNOWN outcome (the write
    may already have landed) and must NEVER release the claim (5E-0b, the
    backlog-#43 probe: a released claim after a committed deposit let a
    same-key retry double-write the money).

    Two latches, both fail-safe (they can only widen the non-release phase,
    never shrink it):

    * **write-commit tripwire** — while the execute body runs, the guard
      latches only on a COMMITTED transaction that carried ORM writes,
      using a three-event handshake on the session:
      ``before_flush`` marks the session (it fires only when tracked ORM
      state is actually flushed — this codebase's money delegates all
      flush explicitly before their commit, and a commit-flush covers the
      rest); ``after_commit`` latches ONLY if that session had flushed
      writes; ``after_rollback`` clears the mark, so a flushed-but-rolled-
      back write (the 5A-2 in-txn bump failure) is demoted back to
      burn-safe. A raise AFTER a write-carrying commit — including from
      inside the delegate's post-commit return path — is therefore
      classified post-commit, never release-eligible. A SELECT-only
      session's clean exit also commits (its read transaction), but never
      flushed and must NOT latch: deterministic rejections after a read
      (db.delete_budget's not-found path → BudgetNotFound) stay PRE-commit
      and release-eligible (pinned: keyed budget-delete retry = the
      documented 404, never a burned 409).
    * **execute-return latch** — a successful ``execute`` return latches
      the guard: outcome/store_result failures are post-commit by
      definition.

    The listeners are registered ONCE per process on the ``Session`` CLASS
    (fired by every sessionmaker-subclass session — including FOREIGN
    session factories, whose write-carrying commits latch too) and record
    into a THREAD-LOCAL, so concurrent attempts on other threads cannot
    trip each other's guard.

    FORBIDDEN delegate patterns (blind spots of this tripwire — an execute
    body whose money write relies on either leaves post-commit failures
    release-eligible; ORM-tracked writes are the law):
    * bulk-only writes via ``query.update()`` / ``query.delete()`` — they
      bypass the unit of work entirely, so no flush fires for them;
    * Core/raw ``engine.begin()`` commits — no ORM Session event fires;
    * savepoint-wrapped writes — a ``begin_nested()`` rollback fires
      ``after_rollback`` and clears the mark, so a subsequent outer-transaction
      write can commit unlatched (verified by event trace). bank-import's
      savepoint design is CALLER_TXN and never enters this scaffold for
      exactly this class of reason.

    In-transaction failures (validation, deterministic guards, the 5A-2
    in-txn bump class: the flushed write rolled back, never committed)
    leave the guard unlatched and the claim releasable — the burn-safe
    semantics, unchanged. A spuriously latched guard degrades safely: the
    retry gets 409 UNKNOWN instead of a re-execution — never a double
    write.
    """

    _tls = threading.local()
    _registered = False
    _register_lock = threading.Lock()
    # session.info key marking "this session flushed ORM writes".
    _WROTE_KEY = "_expense_idempotency_wrote"

    def __init__(self) -> None:
        self.tripped = False

    @classmethod
    def _ensure_listener(cls) -> None:
        if cls._registered:
            return
        with cls._register_lock:
            if cls._registered:
                return
            from sqlalchemy import event
            from sqlalchemy.orm import Session
            event.listen(Session, "before_flush", cls._on_before_flush)
            event.listen(Session, "after_commit", cls._on_after_commit)
            event.listen(Session, "after_rollback", cls._on_after_rollback)
            cls._registered = True

    @classmethod
    def _on_before_flush(cls, session, _flush_context, _instances) -> None:
        # before_flush fires ONLY for a session with tracked ORM state to
        # write (a read-only transaction's commit never flushes). Mark the
        # session; only a COMMIT of this session may then latch the guard.
        if getattr(cls._tls, "active", None) is not None:
            session.info[cls._WROTE_KEY] = True

    @classmethod
    def _on_after_commit(cls, session) -> None:
        guard = getattr(cls._tls, "active", None)
        if guard is not None and session.info.pop(cls._WROTE_KEY, False):
            # A transaction carrying flushed ORM writes committed while the
            # execute body ran: everything after this point is post-commit.
            guard.tripped = True
        session.info.pop(cls._WROTE_KEY, None)

    @classmethod
    def _on_after_rollback(cls, session) -> None:
        # The flushed writes never made it out: back to burn-safe.
        session.info.pop(cls._WROTE_KEY, None)

    @contextlib.contextmanager
    def watching(self):
        """Arm the write-commit tripwire for the calling thread's execute
        body."""
        self._ensure_listener()
        previous = getattr(type(self)._tls, "active", None)
        type(self)._tls.active = self
        try:
            yield self
        finally:
            type(self)._tls.active = previous

    def mark(self) -> None:
        """Latch unconditionally (a successful execute return)."""
        self.tripped = True


@dataclass(frozen=True)
class IdempotencyEngine:
    """The claim/replay/store/release orchestration over db._claim_idempotency.

    One engine per service/operation scope, configured with the variances
    listed in the module docstring. All persistence goes through the
    existing db helpers; sessions are only ever opened via the supplied
    ``session_factory`` (SEPARATE_TXN steps) or handed in by the caller
    (CALLER_TXN steps).
    """

    operation: str
    errors: ErrorMap
    mode: ClaimMode
    release_policy: ReleasePolicy
    hash_allow_nan: bool = True
    # SEPARATE_TXN only. MUST be db.get_session (or a factory whose
    # invocation IS db.get_session()): SEPARATE_TXN claims persist ONLY when
    # the session commits on the context manager's clean exit. Validated at
    # construction — see allow_custom_session_factory for the only escape.
    session_factory: Callable[[], object] | None = None
    allow_custom_session_factory: bool = False

    def __post_init__(self):
        """Fail LOUD at construction on a session factory that would
        silently never commit claims (the 5A-2 bug class)."""
        if self.session_factory is None or self.allow_custom_session_factory:
            return
        import db as db_module
        if self._delegates_to_db_get_session(
                self.session_factory, db_module):
            return
        raise RuntimeError(
            "IdempotencyEngine.session_factory must be db.get_session (or a "
            "factory whose invocation IS db.get_session()): SEPARATE_TXN "
            "claims persist ONLY when the session commits on the "
            "context-manager's CLEAN exit, which db.get_session does. A "
            "custom factory that yields a session which exits WITHOUT "
            "committing (e.g. a plain sessionmaker(bind=...)() session) "
            "silently never commits any claim, so every retry re-executes "
            "the write. If your factory really commits on clean exit, pass "
            "allow_custom_session_factory=True to accept that "
            "responsibility explicitly.")

    @staticmethod
    def _delegates_to_db_get_session(factory, db_module) -> bool:
        """True when ``factory`` IS db.get_session or a thin factory whose
        invocation IS ``db.get_session()`` (the engine's only sanctioned
        auto-commit session source)."""
        if factory is db_module.get_session:
            return True
        probe = factory()
        try:
            # db.get_session is @contextmanager: its product carries the
            # wrapped generator function, so a thin delegation is provable
            # by identity while a foreign factory (e.g. a plain
            # sessionmaker product) is not.
            inner = getattr(db_module.get_session, "__wrapped__", None)
            return (inner is not None
                    and getattr(probe, "func", None) is inner)
        finally:
            close = getattr(probe, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    # ── hash ────────────────────────────────────────────────────────────────

    def request_hash(self, payload: dict) -> str:
        """The engine's configured composition of canonical_request_hash."""
        return canonical_request_hash(payload, allow_nan=self.hash_allow_nan)

    # ── decode ──────────────────────────────────────────────────────────────

    def decode_stored(self, raw) -> ChangedOutcome:
        """Validate a cached ``{"changed", "revision", "affected_ids"}``
        command result; ANYTHING malformed raises the configured UNKNOWN
        error (never a fabricated success)."""
        if self.errors.on_unknown is None:
            raise RuntimeError(
                "decode_stored requires a configured on_unknown factory")
        if not isinstance(raw, dict) \
                or not isinstance(raw.get("changed"), bool) \
                or not isinstance(raw.get("affected_ids"), list):
            raise self.errors.on_unknown(raw)
        try:
            revision = (int(raw["revision"])
                        if raw.get("revision") is not None else None)
            affected = tuple(str(value) for value in raw["affected_ids"])
        except (TypeError, ValueError) as exc:
            raise self.errors.on_unknown(raw) from exc
        return ChangedOutcome(changed=bool(raw["changed"]), revision=revision,
                              affected_ids=affected)

    # ── db outcome → typed service error ────────────────────────────────────

    def _map_db_errors(self, run: Callable[[], object]):
        import db as db_module
        try:
            return run()
        except db_module.IdempotencyConflict as exc:
            raise self.errors.on_conflict(exc) from exc
        except ValueError as exc:
            raise self.errors.on_invalid(exc) from exc
        except RuntimeError as exc:
            if self.errors.on_unknown is None:
                raise
            raise self.errors.on_unknown(exc) from exc

    # ── claim modes ─────────────────────────────────────────────────────────

    def lookup_committed(self, user_id: int, key: str, req_hash: str):
        """Replay/conflict lookup of a COMMITTED result via db's public
        getter (its own transaction); returns the raw cached dict or None.
        The pre-validation replay step: run BEFORE any payload validation so
        a committed retry replays and key reuse maps to the typed conflict."""
        import db as db_module

        def _run():
            return db_module.get_mutation_idempotency_result(
                int(user_id), self.operation, key, req_hash)

        return self._map_db_errors(_run)

    def claim(self, user_id: int, key: str, req_hash: str):
        """SEPARATE_TXN: durable claim in its own committed transaction
        (claim-first). Returns ``(marker, replay)`` from
        db._claim_idempotency, with db-level outcomes mapped to the
        configured typed errors."""
        if self.mode is not ClaimMode.SEPARATE_TXN:
            raise RuntimeError(
                "claim() requires ClaimMode.SEPARATE_TXN")
        import db as db_module
        # session acquisition stays OUTSIDE the mapped region: an
        # infrastructure failure here is not an idempotency outcome.
        with self._session() as session:

            def _run():
                return db_module._claim_idempotency(
                    session, int(user_id), self.operation, key, req_hash)

            return self._map_db_errors(_run)

    def claim_on_session(self, session, user_id: int, key: str,
                         req_hash: str):
        """CALLER_TXN: durable claim on the CALLER's session — it commits
        (or rolls back) together with the write, so the transaction itself
        is the arbitration. Returns ``(marker, replay)``; both None when no
        key was supplied."""
        if self.mode is not ClaimMode.CALLER_TXN:
            raise RuntimeError(
                "claim_on_session() requires ClaimMode.CALLER_TXN")
        import db as db_module

        def _run():
            return db_module._claim_idempotency(
                session, int(user_id), self.operation, key, req_hash)

        return self._map_db_errors(_run)

    # ── store ───────────────────────────────────────────────────────────────

    def store_result(self, user_id: int, key: str, req_hash: str,
                     cache: dict) -> None:
        """SEPARATE_TXN store: attach the replayable result to the claim in
        its own committed transaction. A failure here leaves the claim with
        an undecodable payload, which the replay path reports as UNKNOWN —
        never a fabricated success."""
        if self.mode is not ClaimMode.SEPARATE_TXN:
            raise RuntimeError(
                "store_result() requires ClaimMode.SEPARATE_TXN")
        import db as db_module
        with self._session() as session:
            marker, _replay = db_module._claim_idempotency(
                session, int(user_id), self.operation, key, req_hash)
            if marker is not None:
                marker.response_json = encode_stored_result(cache)

    # ── release ─────────────────────────────────────────────────────────────

    def release_claim(self, user_id: int, key: str) -> None:
        """Delete the durable claim row (own committed transaction).

        Refused LOUDLY on CALLER_TXN engines: their claim is owned by the
        caller's transaction — the ONLY arbiter of the claim's fate. An
        external delete could remove a COMMITTED claim + stored result, so
        the next retry would re-execute an already-committed write."""
        if self.mode is ClaimMode.CALLER_TXN:
            raise RuntimeError(
                "release_claim() refused on a CALLER_TXN engine: the claim "
                "is owned by the caller's transaction and only that "
                "transaction may remove it — an external release could "
                "delete a committed claim and stored result, turning the "
                "next retry into a duplicate write")
        import db as db_module
        with self._session() as session:
            session.query(db_module.MutationIdempotency).filter(
                db_module.MutationIdempotency.actor_id == int(user_id),
                db_module.MutationIdempotency.operation == self.operation,
                db_module.MutationIdempotency.key == key,
            ).delete()

    def release_on_failure(self, user_id: int, key: str) -> bool:
        """Apply the configured release policy after a failed write; returns
        whether a release was performed. NEVER_RELEASE_ON_UNKNOWN engines
        never release — a crash-window claim stays claimed (short-circuit
        before any session use). RELEASE_ON_FAILURE engines route through
        release_claim, which REFUSES on CALLER_TXN: the caller's transaction
        already arbitrated the outcome, so an external release could only
        destroy a committed claim."""
        if self.release_policy is not ReleasePolicy.RELEASE_ON_FAILURE:
            return False
        self.release_claim(user_id, key)
        return True

    # ── internals ───────────────────────────────────────────────────────────

    def _session(self):
        """Transactional session from the configured factory
        (db.get_session commits on clean exit)."""
        if self.session_factory is None:
            raise RuntimeError(
                "IdempotencyEngine.session_factory is required for "
                "SEPARATE_TXN steps")
        return self.session_factory()


def run_idempotent(
        engine: IdempotencyEngine, user_id: int, payload: dict,
        key: str | None, *,
        execute: Callable[[object], object],
        outcome: Callable[[object], tuple[object, dict]],
        validate: Callable[[], object] | None = None,
        decode: Callable[[object], object] | None = None,
        on_error: Callable[[Exception], Exception | None] | None = None,
        key_required: Callable[[], Exception] | None = None,
        release_on_error: bool = True):
    """The ONE per-command idempotency ORCHESTRATION (slice 5E-0).

    Before this helper, every SEPARATE_TXN consumer (receipts, budgets,
    savings) hand-rolled the same ~25-line scaffold around the engine —
    hash → pre-validation replay → validate → claim → decode-replay →
    execute → release-on-failure → outcome → store-result. This function is
    that scaffold, extracted ONCE. The lifecycle order is load-bearing and
    FIXED here (money-safety law):

      1. required-key gate            (before hashing — receipts)
      2. ``engine.request_hash(payload)`` (always, even keyless: the
         receipts/budgets/savings ``allow_nan=False`` composition must
         reject a non-finite amount BEFORE any validation, exactly as the
         former hand-rolled copies did)
      3. pre-validation replay via ``engine.lookup_committed`` — a committed
         retry replays and key reuse conflicts BEFORE any validation runs
      4. ``validate()``               (optional; BEFORE the claim so a
         rejected input never claims and never releases)
      5. claim (claim BEFORE any side effect) + decode-replay of a
         concurrent/crash-window winner; decoding happens OUTSIDE the
         release path so an undecodable claim STAYS claimed (UNKNOWN)
      6. ``execute(validated)`` — the ONLY side-effecting step; ANY
         WRITE-CARRYING transaction it commits — or its successful return —
         latches the attempt's POST-COMMIT phase (``_PostCommitGuard``;
         read-only clean-exit commits never latch, and bulk/Core-only
         writes are forbidden delegate patterns — see the guard)
      7. on failure: a POST-COMMIT failure (raised after a commit inside the
         attempt, or after a successful execute return — outcome phase and
         store_result crashes included) propagates RAW and NEVER releases:
         the claim stays result-less so the same-key retry replays as the
         typed UNKNOWN instead of re-executing against moved state. A
         PRE-commit failure (validation, deterministic guards, in-transaction
         bumps — no commit fired) releases per policy, then ``on_error(exc)``
         — a truthy return is raised ``from exc`` (typed wire error),
         ``None`` re-raises the original exception raw
      8. ``outcome(result) -> (final, cache)``; ``cache`` is stored under
         the claim (only when a key exists) and ``final`` returned

    Parameterized variances (exactly the ones that differ between the
    former copies — nothing else):

    * ``key_required`` — zero-arg factory raising the typed error when a
      key is MANDATORY (receipts); None keeps the key optional (budgets/
      savings run the write keylessly without any idempotency state).
    * ``validate`` — endpoint validation between replay and claim; its
      return value is handed to ``execute`` so derived values (converted
      EUR, resolved names) cross the seam without recomputation.
    * ``decode`` — replay decoder; defaults to ``engine.decode_stored``
      (the shared ``{"changed","revision","affected_ids"}`` shape mapped to
      the UNKNOWN error); consumers with their own outcome dataclass pass
      their wrapper so the public return type is preserved.
    * ``on_error`` — maps the command-layer exception to the typed wire
      error inside the release path (CommandError → MUTATION_REJECTED
      families); None releases and re-raises raw (budget db writes).
    * ``release_on_error`` — applies to PRE-commit execute failures only;
      the POST-COMMIT phase never releases regardless of this flag (see
      step 7). False additionally keeps the claim on pre-commit failures —
      used by the one command whose write commits in db's OWN session
      (savings rename_goal), which releases itself pre-write.

    SEPARATE_TXN only. The CALLER_TXN consumers (dashboard/bank-import
    commands) keep their own orchestration by design: their claim rides the
    command's session, the result snapshot is attached pre-commit
    (``store_result_on_marker``), commit/rollback IS the arbitration, and
    their cached payloads are richer than the shared outcome shape.
    """
    if not key and key_required is not None:
        raise key_required()
    req_hash = engine.request_hash(payload)
    if key:
        raw = engine.lookup_committed(int(user_id), key, req_hash)
        if raw is not None:
            return (decode or engine.decode_stored)(raw)
    validated = validate() if validate is not None else None
    if key:
        _marker, replay = engine.claim(int(user_id), key, req_hash)
        if replay is not None:
            # Decode OUTSIDE the release path: an undecodable claim must
            # stay in place (the outcome is unknown; the key must not be
            # silently reused).
            return (decode or engine.decode_stored)(replay)
    post_commit = _PostCommitGuard()
    try:
        with post_commit.watching():
            # Any transaction the execute body commits latches the guard:
            # from that moment the write may have landed, so the attempt's
            # remaining failures are UNKNOWN-outcome, never release-eligible.
            result = execute(validated)
        post_commit.mark()  # a successful execute return is post-commit too
        final, cache = outcome(result)
        if key:
            engine.store_result(int(user_id), key, req_hash, cache)
        return final
    except Exception as exc:
        if post_commit.tripped:
            # POST-COMMIT failure of ANY origin (a post-commit raise inside
            # execute, the outcome phase, a store_result crash): the write
            # moved at most once, so releasing the claim here would let a
            # same-key retry re-execute against moved state (the probed
            # double money write). The claim stays result-less — the retry
            # replays as the typed UNKNOWN; a NEW key is the new intent.
            # The original exception propagates raw, exactly as the
            # outcome/store phases always have.
            raise
        if key and release_on_error:
            engine.release_on_failure(int(user_id), key)
        mapped = on_error(exc) if on_error is not None else None
        if mapped is None:
            raise
        raise mapped from exc
