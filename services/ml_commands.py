"""services/ml_commands.py — idempotent desktop ML-model lifecycle (Wave 8-A).

Service-owned wrapper around db's audited ML delegates (db.activate_ml_model /
db.deactivate_ml_model / db.discard_ml_model_version) for the desktop ML
endpoints. The structure mirrors services/settings_commands.py and
services/household_commands.py, so the HTTP layer never touches sessions, ORM
rows, or db internals (the service-owned-writes law): claim-first durable
idempotency via services/idempotency.py, SEPARATE_TXN claims, and
run_idempotent's DEFAULT release_on_error=True — the 5E-0b engine invariant.
Each delegate below is all-or-nothing (deterministic guards raise in-session
before any write; the write commits in the delegate's own transaction under
db's _ml_lifecycle serialization), so a PRE-commit failed attempt gives the
key back burn-safely and a same-key retry re-executes into the SAME
rejection; a failure past the _PostCommitGuard latch NEVER releases (the
retry replays as 409 IDEMPOTENCY_UNKNOWN_OUTCOME).

Legacy parity anchors (app_pages/settings.py tab_ml, the ML-01 UI):

* ids travel in paths; the wire id is the ml_models ROW id. The delegates
  speak (user_id, name, version), so every command first resolves the row
  user-scoped (the household_view read pattern) — another user's model id is
  indistinguishable from a nonexistent one (404 MODEL_NOT_FOUND).
* activate  → legacy "«name» v«version» activated." success wording.
* deactivate → legacy toast "Model deactivated — nothing was deleted.";
  the delegate is idempotent (None when nothing is active) and the surface
  mirrors that with changed=False and the same non-destructive message.
  Another active version is a 409 MODEL_STATE_CONFLICT.
* discard   → legacy toast "Candidate discarded."; discarding the ACTIVE
  model is the delegate's exact ValueError guard
  ("cannot discard the active model — deactivate it first") surfaced as a
  409 MODEL_STATE_CONFLICT — a state conflict, not a validation error.
* NO data_revision bump: the legacy tab calls the delegates directly without
  q.bump_db_version. MlOutcome.revision is the MODEL lifecycle revision
  (ml_models.revision), not the data revision.

Optimistic concurrency: every command needs the If-Match revision that the
client read (the dashboard convention). It is part of the request hash, and
the delegate compares it inside the write transaction, so a stale request is
a 409 MODEL_REVISION_CONFLICT that changes nothing.

Read model (``ml_view``) — the legacy tab's data assembly as data: versions
grouped per name (the tab groups by name), the ACTIVE row, the CANDIDATE
(newest version when it differs from the active one), the tab's verbatim
candidate-status strings, the full version history (oldest→newest, what the
tab's version-history select renders), the tab's stale badge condition
(active fingerprint ≠ fingerprint of the expenses now → "your data changed since
training"), the labelled-expense count (#23: rows carrying a category) and
the ml_status_line composition. forecasting.ml_status_line is a PURE function
(no session state) so the desktop composes the SAME line from the SAME inputs;
forecasting.py is imported lazily here.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)

# Shared operation scopes inside mutation_idempotency (one per wire
# endpoint, mirroring household_commands' scopes).
ACTIVATE_OPERATION = "ml.activate"
DEACTIVATE_OPERATION = "ml.deactivate"
DISCARD_OPERATION = "ml.discard"

_UNKNOWN_DETAIL = {
    "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
    "message": "The outcome of a previous attempt with this Idempotency-Key "
               "is unknown — verify your ML models, then retry with a NEW "
               "key.",
}
_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
}

# The delegates' exact state guards (db.discard_ml_model_version and
# db.deactivate_ml_model).
DISCARD_ACTIVE_MESSAGE = ("cannot discard the active model — deactivate it "
                          "first")
NOT_ACTIVE_MESSAGE = "this model version is not the active one"

# Legacy wording (app_pages/settings.py tab_ml toasts).
ACTIVATE_MESSAGE = "{name} v{version} activated."
DEACTIVATE_MESSAGE = "Model deactivated — nothing was deleted."
DISCARD_MESSAGE = "Candidate discarded."
# No legacy anchor exists (the tab only renders buttons for existing rows);
# one envelope for the user-scoped missing-model state.
MODEL_NOT_FOUND_DETAIL = {"code": "MODEL_NOT_FOUND",
                          "message": "Model not found."}


class MlCommandError(Exception):
    """An ML command rejection with a wire-ready detail."""

    status = 422

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "ML command rejected")
        self.detail = dict(detail)


class MlModelNotFound(MlCommandError):
    status = 404


class MlStateConflict(MlCommandError):
    status = 409


class MlRevisionRequired(MlCommandError):
    status = 428


class MlRevisionInvalid(MlCommandError):
    status = 400


class MlRejected(MlCommandError):
    status = 422


class MlIdempotencyConflict(MlCommandError):
    status = 409


class MlIdempotencyInvalid(MlCommandError):
    status = 400


class MlIdempotencyUnknownOutcome(MlCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: MlIdempotencyConflict(dict(_CONFLICT_DETAIL)),
    on_invalid=lambda exc: MlIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc)}),
    on_unknown=lambda exc: MlIdempotencyUnknownOutcome(
        dict(_UNKNOWN_DETAIL)),
)


def _session_factory():
    """Transactional session (db.get_session commits on clean exit)."""
    from db import get_session
    return get_session()


def _engine(operation: str) -> IdempotencyEngine:
    """Engine bound to one ML operation scope (SEPARATE_TXN claim +
    release-on-failure: every delegated command below is all-or-nothing, so
    a failed attempt is always burn-safe — PRE-commit failures release;
    POST-commit failures keep the claim per the engine's 5E-0b latch)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session_factory)


@dataclass(frozen=True)
class MlOutcome:
    """Detached write result (safe to hold after commit / to replay).

    ``revision`` is the model lifecycle revision after the command and
    ``version`` the affected model version. ``message`` carries the legacy
    success wording so a keyed replay renders the identical response.
    """

    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    message: str | None = None
    version: int | None = None


def request_hash(payload: dict) -> str:
    """Stable hash over the CLIENT payload (canonical JSON, allow_nan=False).

    Identical composition to the settings/household family: the hash covers
    only what the client sent (the model id and If-Match), so a retry with
    the same payload is a REPLAY even if model state moved."""
    return canonical_request_hash(payload, allow_nan=False)


def _decode_stored(raw) -> MlOutcome:
    """Validate a cached command result; anything malformed is UNKNOWN.

    The cache is the shared ``{"changed", "revision", "affected_ids"}`` shape
    plus the ml-specific ``message`` and ``version`` (the documented
    richer-payload variance, as with dashboards/household)."""
    base = _engine(ACTIVATE_OPERATION).decode_stored(raw)
    value = raw.get("message")
    if value is not None and not isinstance(value, str):
        raise MlIdempotencyUnknownOutcome(dict(_UNKNOWN_DETAIL))
    return MlOutcome(changed=base.changed,
                     revision=base.revision,
                     affected_ids=base.affected_ids,
                     message=value, version=raw.get("version"))


def _outcome_and_cache(result: MlOutcome) -> tuple[MlOutcome, dict]:
    """Detached outcome + its replayable ``response_json`` cache dict."""
    return result, {"changed": result.changed, "revision": result.revision,
                    "affected_ids": list(result.affected_ids),
                    "message": result.message, "version": result.version}


def _map_delegate_error(exc: Exception) -> Exception | None:
    """db delegate guards → wire-ready typed rejections (EXACT messages).

    KeyError (db.activate_ml_model's "evaluated model … not found" — the row
    vanished or carries no metrics) maps to 404 with the delegate's own
    wording; a stale revision maps to 409 MODEL_REVISION_CONFLICT; the
    discard-active and not-active ValueErrors map to 409 MODEL_STATE_CONFLICT;
    any other ValueError (artifact integrity guards: hash mismatch, missing
    file metadata) surfaces verbatim as 422 MUTATION_REJECTED. Anything else
    re-raises raw (the scaffold's release still applies)."""
    from db import MlRevisionConflict
    if isinstance(exc, MlRevisionConflict):
        return MlStateConflict({
            "code": "MODEL_REVISION_CONFLICT", "message": str(exc),
            "details": {"expected": exc.expected, "current": exc.current}})
    if isinstance(exc, KeyError):
        return MlModelNotFound({"code": "MODEL_NOT_FOUND",
                                "message": str(exc.args[0]) if exc.args
                                else "Model not found."})
    if isinstance(exc, ValueError):
        if str(exc) in (DISCARD_ACTIVE_MESSAGE, NOT_ACTIVE_MESSAGE):
            return MlStateConflict({"code": "MODEL_STATE_CONFLICT",
                                    "message": str(exc)})
        return MlRejected({"code": "MUTATION_REJECTED", "message": str(exc)})
    return None


def _find_row(user_id: int, model_id: int):
    """The caller's ml_models row for ``model_id`` (user-scoped), or None.

    Direct read in the household_commands.household_view pattern (a service
    read, never a write); the delegates stay the ONLY writers."""
    import db as db_module
    with db_module.get_session() as session:
        row = (session.query(db_module.MlModel)
               .filter(db_module.MlModel.user_id == int(user_id),
                       db_module.MlModel.id == int(model_id))
               .first())
        if row is None:
            return None
        return {"id": int(row.id), "name": str(row.name),
                "version": int(row.version)}


def _resolve(user_id: int, model_id: int,
             if_match: str | None) -> tuple[str, int, int]:
    """(name, version, expected revision), or the typed 404 / 428 / 400.

    validate raises BEFORE any claim, so a rejected lookup never claims and
    never releases. The revision is only parsed here; the delegate compares
    it inside its transaction."""
    row = _find_row(user_id, model_id)
    if row is None:
        raise MlModelNotFound(dict(MODEL_NOT_FOUND_DETAIL))
    if if_match is None:
        raise MlRevisionRequired({
            "code": "MODEL_REVISION_REQUIRED",
            "message": "If-Match revision is required"})
    try:
        expected = int(if_match.strip().strip('"'))
    except ValueError as exc:
        raise MlRevisionInvalid({
            "code": "MODEL_REVISION_INVALID",
            "message": "If-Match must contain a model revision"}) from exc
    return row["name"], row["version"], expected


# ── Commands ──────────────────────────────────────────────────────────────────

def activate(user_id: int, *, model_id: int, if_match: str | None = None,
             idempotency_key: str | None = None) -> MlOutcome:
    """Activate one evaluated model version (db.activate_ml_model — artifact
    verification, per-name single-active flip; audited state lives in the
    delegate). A missing row is the typed 404 raised in validate (PRE-claim,
    burn-safe); the delegate's own not-found/no-metrics KeyError maps to the
    same 404 with its exact wording."""
    payload = {"model_id": int(model_id), "if_match": if_match}

    def _validate() -> tuple[str, int, int]:
        return _resolve(int(user_id), int(model_id), if_match)

    def _execute(resolved: tuple[str, int, int]) -> MlOutcome:
        import db as db_module
        name, version, expected = resolved
        info = db_module.activate_ml_model(int(user_id), name, version,
                                           expected_revision=expected)
        return MlOutcome(
            changed=True, revision=info.revision, version=version,
            affected_ids=(str(int(model_id)),),
            message=ACTIVATE_MESSAGE.format(name=name, version=version))

    return run_idempotent(
        _engine(ACTIVATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def deactivate(user_id: int, *, model_id: int, if_match: str | None = None,
               idempotency_key: str | None = None) -> MlOutcome:
    """Turn the model's active flag off WITHOUT deleting anything
    (db.deactivate_ml_model: artifacts and every version are kept — the
    legacy "nothing was deleted" promise). The delegate is idempotent:
    nothing active is a clean no-op (changed=False, same message)."""
    payload = {"model_id": int(model_id), "if_match": if_match}

    def _validate() -> tuple[str, int, int]:
        return _resolve(int(user_id), int(model_id), if_match)

    def _execute(resolved: tuple[str, int, int]) -> MlOutcome:
        import db as db_module
        name, version, expected = resolved
        info = db_module.deactivate_ml_model(int(user_id), name, version,
                                             expected_revision=expected)
        return MlOutcome(
            changed=info is not None, version=version,
            revision=info.revision if info is not None else expected,
            affected_ids=(str(int(model_id)),) if info is not None else (),
            message=DEACTIVATE_MESSAGE)

    return run_idempotent(
        _engine(DEACTIVATE_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


def discard(user_id: int, *, model_id: int, if_match: str | None = None,
            idempotency_key: str | None = None) -> MlOutcome:
    """Delete ONE evaluated candidate version, never the active model
    (db.discard_ml_model_version). The active-version guard is the
    delegate's exact ValueError → 409 MODEL_STATE_CONFLICT; a row that is
    (or became) missing is the typed 404 raised inside execute (PRE-commit,
    so a keyed failed attempt releases and the retry rejects again)."""
    payload = {"model_id": int(model_id), "if_match": if_match}

    def _validate() -> tuple[str, int, int]:
        return _resolve(int(user_id), int(model_id), if_match)

    def _execute(resolved: tuple[str, int, int]) -> MlOutcome:
        import db as db_module
        name, version, expected = resolved
        removed = db_module.discard_ml_model_version(
            int(user_id), name, version, expected_revision=expected)
        if not removed:
            raise MlModelNotFound(dict(MODEL_NOT_FOUND_DETAIL))
        return MlOutcome(changed=True, revision=expected + 1, version=version,
                         affected_ids=(str(int(model_id)),),
                         message=DISCARD_MESSAGE)

    return run_idempotent(
        _engine(DISCARD_OPERATION), int(user_id), payload, idempotency_key,
        validate=_validate, execute=_execute,
        outcome=_outcome_and_cache, decode=_decode_stored,
        on_error=_map_delegate_error,
    )


# ── Reads ─────────────────────────────────────────────────────────────────────

def _version_item(row) -> dict:
    """One ml_models row as a detached plain dict (the wire item; artifact
    paths/hashes deliberately have NO key — server filesystem details are
    not wire data, and the route model is extra="forbid" so an accidental
    over-projection fails loud)."""
    return {
        "id": int(row.id),
        "name": str(row.name),
        "version": int(row.version),
        "trained_rows": int(row.trained_rows or 0),
        "trained_at": row.trained_at,
        "dataset_fingerprint": str(row.dataset_fingerprint or ""),
        "metrics": dict(row.metrics or {}),
        "is_active": bool(row.active),
        "revision": int(row.revision),
    }


def categorizer_state(user_id: int, expenses_df) -> dict:
    """Which category model versions can answer now, for Settings and Home.

    `active` is the active version, `doubt` its categorizer_doubt, and `lost`
    says that it cannot be trained again (NJO-167). `newer` is the version to
    activate with its doubt: the newest one that may choose, or else the one
    for the expenses of now. `unusable` are the versions that cannot be
    trained: their rows were not kept and the expenses changed."""
    import db as db_module
    from forecasting import (CATEGORIZER_NAME, _dataset_fingerprint,
                             categorizer_doubt, is_categorizer_ready)
    fingerprint = _dataset_fingerprint(expenses_df)
    model = db_module.MlModel
    with db_module.get_session() as session:
        rows = (session.query(model.version, model.active, model.metrics,
                              model.dataset_fingerprint, model.training_rows.isnot(None))
                .filter(model.user_id == int(user_id), model.name == CATEGORIZER_NAME)
                .order_by(model.version).all())
    state = {"active": None, "doubt": None, "lost": False, "newer": None,
             "unusable": set(), "fingerprint": fingerprint}
    for version, active, metrics, trained_on, has_rows in rows:      # the oldest first
        doubt = categorizer_doubt(metrics or {})
        usable = has_rows or trained_on == fingerprint
        if not usable:
            state["unusable"].add(version)
        if active:      # while it is in memory, it still answers
            state.update(active=version, doubt=doubt, lost=not usable and not
                         is_categorizer_ready(int(user_id), trained_on))
        elif usable and doubt is None:
            state["newer"] = (version, None)
        elif trained_on == fingerprint and state["newer"] is None:
            state["newer"] = (version, doubt)
    return state


def ml_view(user_id: int) -> dict:
    """Read model for GET /ml/models — the legacy tab's data assembly.

    Mirrors app_pages/settings.py tab_ml: versions grouped per name
    (oldest→newest), the ACTIVE row, the CANDIDATE (the newest version when
    it differs from the active one), the tab's verbatim candidate-status
    strings, the stale-badge condition (active fingerprint ≠ fingerprint of
    the expenses now, because the newest version can be discarded, NJO-162),
    the labelled-expense count (#23) and whether the active version can still
    answer (NJO-167), feeding forecasting.ml_status_line for the
    expense_categorizer — the same pure composition the tab renders."""
    import db as db_module
    with db_module.get_session() as session:
        rows = (session.query(db_module.MlModel)
                .filter(db_module.MlModel.user_id == int(user_id))
                .order_by(db_module.MlModel.name, db_module.MlModel.version)
                .all())
        items = [_version_item(row) for row in rows]

    expenses_df = db_module.get_expenses(int(user_id))
    labelled = (0 if expenses_df is None or expenses_df.empty
                else int(expenses_df["category"].notna().sum()))

    by_name: dict[str, list[dict]] = {}
    for item in items:
        by_name.setdefault(item["name"], []).append(item)

    from forecasting import CATEGORIZER_NAME, ml_status_line
    state = categorizer_state(user_id, expenses_df)
    fingerprint = state["fingerprint"]

    groups: list[dict] = []
    active_model_id: int | None = None
    for name in sorted(by_name):
        versions = sorted(by_name[name], key=lambda item: item["version"])
        active = next((v for v in versions if v["is_active"]), None)
        newest = versions[-1]
        has_candidate = active is None or newest["version"] != active["version"]
        candidate = newest if has_candidate else None
        if candidate is None:
            candidate_status = None
        elif name == CATEGORIZER_NAME and candidate["version"] in state["unusable"]:
            candidate_status = ("Cannot be used any more: its training data was "
                                "not kept and your expenses changed")
        elif active is None:
            # tab_ml CANDIDATE-state wording (verbatim)
            candidate_status = "New candidate awaiting your review"
        else:
            candidate_status = (f"Candidate v{newest['version']} — newer "
                                f"than the active v{active['version']}")
        if active is not None:
            if active_model_id is None:
                active_model_id = active["id"]
        groups.append({
            "name": name,
            "active": active,
            # tab_ml ACTIVE badge condition: the data changed since training
            "active_stale": (active is not None
                             and active["dataset_fingerprint"]
                             != (fingerprint if name == CATEGORIZER_NAME
                                 else newest["dataset_fingerprint"])),
            "candidate": candidate,
            "candidate_status": candidate_status,
            "versions": versions,
        })

    status_line = ml_status_line(
        state["active"], labelled, doubt=state["doubt"],
        has_candidate=state["newer"] is not None,
        discarded=db_module.is_ml_dataset_discarded(
            int(user_id), CATEGORIZER_NAME, fingerprint),
        lost=state["lost"], newer=state["newer"])
    return {"models": groups, "active_model_id": active_model_id,
            "status_line": status_line, "labelled_count": labelled}
