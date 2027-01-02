"""
sync_core.py — Device sync protocol: apply client changes with conflict
detection against the server state, and produce server snapshots.

v2 security model:
- Every change is validated against a per-table field schema (explicit
  whitelist + type/enum coercion).
- Fields this version does not know are kept in sync_extra_fields and returned
  unchanged with the record. They never reach a database column. Names that
  belong to any synced table or model are REJECTED (see split_unknown_fields).
- `since` is the device's server-recorded last_sync_at (issued by the
  server) — the client cannot pass null/future timestamps to bypass conflict
  detection. A client can only name an EARLIER cursor: the one it had stored
  when the user made the edit (`base`), or say that it had none.
- Compare-and-update runs in ONE database session (no TOCTOU window).
- Record existence checks are scoped to the user (no cross-account oracle).
- Business invariants (>0, <=MAX_AMOUNT / MAX_SAVINGS_TARGET, enum checks)
  are enforced centrally; derived *_eur fields are server-computed via
  to_eur(amount,currency,rates) using the user's stored rates, never
  trusted from the client (PATTERN-01 fix for T3-CURRENCY-001/004 and analogs).
- Loan payment metadata (loan_payment_type, loan_surcharge_eur) is whitelisted
  with validation (INTEGRATION-C-001).

Conflict rule (simple and reviewable): if a record was edited on the server
AFTER the version the device edited (`base`, else its last sync) AND the device wants to write different values,
the change is NOT applied — it is recorded in sync_conflicts for manual
resolution in Settings → Sync. If the device had no cursor, that version is unknown,
and every edit of the record after its creation counts. Re-sending a change whose conflict is still
unresolved returns the same conflict, also after the device cursor advanced.

Deletion wins. An edit of a deleted row is a conflict, also if the device edited
after the deletion: it can still show the row. If the row has the same values, the
device gets the deleted row again instead. For loans and holdings each edit of a
deleted row is a conflict, and deleting it again succeeds without changing it.
Dashboards keep an edit of a deleted row.

Savings and income entries that another money flow wrote (for example interest
or a term deposit): a change that the PC pages refuse is always a conflict, and
only the version of the PC can be kept (check_managed_entry).
"""

import json
import math
import re
from datetime import datetime, date, timedelta

from sqlalchemy import and_, or_

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from db import (
    get_session, Expense, Income, Savings, SavingsAccount, Loan, Holding,
    Budget, Recurring, Trip, Dashboard, User,
    SyncConflict, SyncExtraFields, add_sync_conflict, log_audit, get_settings, _utcnow,
    TAXONOMY_RESERVED_CATEGORY, known_taxonomy,
    bump_data_revision, device_cursor_state, forget_future_cursors,
    new_sync_cursor, touch_device_sync,
)
from utils import (
    CATEGORIES, remap_category_subcategory,
    MAX_AMOUNT, MAX_SAVINGS_TARGET, SUPPORTED_CURRENCIES,
    INCOME_TYPES,
    get_rates, to_display, to_eur,
)
from domain.dashboard_definition import (
    DashboardDefinitionError,
    validate_dashboard_definition,
)
from domain.dashboard_identity import canonical_dashboard_id, dashboard_id_matches
from services.day_rates import rates_of_day, uses_latest_rate
from services.portfolio_commands import scale_holding_lots

SYNC_MODELS = {"expenses": Expense, "income": Income, "savings": Savings,
               "savings_accounts": SavingsAccount,
               # Sync v4: the phone's loans + holdings join
               # the whitelist — additive only; existing tables untouched.
               "loans": Loan, "holdings": Holding,
               # r20/r24: recurring templates sync; budgets DO NOT — Budget's
               # PK is a server-owned INTEGER autoincrement, incompatible with
               # offline-first client-minted string ids (create_record would
               # reject every client id). Revisit if budgets ever migrate to
               # uuid PKs. The phone reads them from GET /api/v2/bootstrap. See tests/test_sync_v3.py::test_budgets_excluded.
               "recurring": Recurring, "trips": Trip,
               "dashboards": Dashboard}
PROTECTED = ("id", "user_id", "created_at", "updated_at", "revision")

TRIP_SYNC_FIELDS = ("id", "user_id", "name", "destination", "start_date",
                    "end_date", "envelope_eur", "envelope_amount",
                    "envelope_currency", "envelope_rate", "envelope_rate_at",
                    "dest_currency", "latitude", "longitude", "geocoded_at",
                    "participants_json", "checklist_json", "archived_at",
                    "deleted_at", "revision", "created_at",
                    "updated_at")

# Fields that may legitimately arrive as null from devices (nullable model
# columns); everything else must be typed per FIELD_SCHEMAS.
NULLABLE_FIELDS = {
    "expenses": {"trip_id", "deleted_at"},
    "income": {"deleted_at"},
    "savings": {"deleted_at"},
    "savings_accounts": {"deleted_at"},
    "loans": {"start_date", "deleted_at"},
    "holdings": {"last_price_date", "deleted_at"},
    "recurring": {"due_day", "start_month", "notes", "deleted_at"},
    "trips": {"start_date", "end_date", "participants_json", "checklist_json",
              "envelope_amount", "envelope_currency", "envelope_rate",
              "envelope_rate_at", "latitude", "longitude", "geocoded_at",
              "archived_at", "deleted_at"},
    "dashboards": {"household_id", "deleted_at"},
}

# Fields a NEW record must include (the server fills id/user_id itself);
# updates may send any subset.
REQUIRED_FIELDS = {
    "expenses": ("date",),
    "income": ("date",),
    "savings": ("date",),
    "savings_accounts": ("goal_name",),
    "loans": ("name",),
    "holdings": ("symbol",),
    "trips": ("name",),
    "dashboards": ("name", "definition_json"),
}

# Protocol version (Sync v4). Clients send schema_version on every call;
# None (legacy clients) is accepted as current for backward compatibility.
PROTOCOL_VERSION = 4

MAX_CHANGES = 500        # reject sync calls with more changes
SNAPSHOT_LIMIT = 5000    # cap snapshot rows per table
# Read rows from this long before the cursor: a PC edit gets its updated_at
# before its commit, and can wait 5 s (busy_timeout in db.py) for the lock.
SNAPSHOT_OVERLAP = timedelta(seconds=10)
STR_MAX = 500            # cap string field length
MAX_DASHBOARD_DEFINITION_VERSION = 100
MAX_EXTRA_BYTES = 8192   # cap unknown fields per record (JSON text)
MAX_EXTRA_DEPTH = 10     # cap their nesting


def _validate_dashboard_definition(value):
    """Return the shared canonical definition or a sync validation error."""
    try:
        return validate_dashboard_definition(value)
    except DashboardDefinitionError as exc:
        raise ValueError(f"definition_json: {exc}") from exc

FIELD_SCHEMAS = {
    "expenses": {
        "date": "date", "category": "str", "subcategory": "str",
        "description": "str", "amount": "float", "currency": "str",
        "amount_eur": "float", "recurring": "bool", "rec_template_id": "str",
        "loan_id": "str", "trip_id": "str", "loan_payment_type": "str", "loan_surcharge_eur": "float",
        "notes": "str", "is_deleted": "bool", "deleted_at": "datetime",
    },
    "income": {
        "date": "date", "source": "str", "income_type": "str", "hours": "float",
        "rate": "float", "budgeted": "float", "actual": "float",
        "currency": "str", "budgeted_eur": "float", "actual_eur": "float",
        "notes": "str", "is_deleted": "bool", "deleted_at": "datetime",
    },
    "savings": {
        "date": "date", "goal_name": "str", "target_eur": "float",
        "deposited": "float", "currency": "str", "deposited_eur": "float",
        "interest_rate": "float", "notes": "str",
        "is_deleted": "bool", "deleted_at": "datetime",
    },
    "savings_accounts": {
        "goal_name": "str", "name": "str", "amount": "float",
        "currency": "str", "amount_eur": "float", "annual_rate": "float",
        "start_date": "date", "maturity_date": "date", "status": "str",
        "notes": "str", "is_deleted": "bool", "deleted_at": "datetime",
    },
    "loans": {
        "name": "str", "principal": "float", "currency": "str",
        "principal_eur": "float", "annual_rate": "float",
        "start_date": "date", "term_months": "int", "payment_day": "int",
        "status": "str", "early_repayment_surcharge_type": "str",
        "early_repayment_surcharge_value": "float", "notes": "str",
        "deleted_at": "datetime",
    },
    "holdings": {
        "symbol": "str", "name": "str", "quantity": "float",
        "currency": "str", "cost_total": "float", "cost_eur": "float",
        "last_price": "float", "last_price_date": "datetime",
        "deleted_at": "datetime",
    },
    # r24: recurring expense templates sync; budgets excluded (integer PK,
    # see SYNC_MODELS note).
    "recurring": {
        "category": "str", "subcategory": "str", "description": "str",
        "amount": "float", "currency": "str", "amount_eur": "float",
        "due_day": "int", "start_month": "str", "notes": "str",
        "active": "bool", "sort_order": "int", "is_deleted": "bool",
        "deleted_at": "datetime",
    },
    "trips": {
        "name": "str", "destination": "str", "start_date": "date",
        "end_date": "date", "envelope_eur": "float",
        "envelope_amount": "float", "envelope_currency": "str",
        "envelope_rate": "float", "envelope_rate_at": "datetime",
        "dest_currency": "str", "latitude": "float", "longitude": "float",
        "geocoded_at": "datetime", "archived_at": "datetime",
        "deleted_at": "datetime", "participants_json": "participants",
        "checklist_json": "checklist",
    },
    "dashboards": {
        "name": "str", "scope": "str", "household_id": "int",
        "definition_json": "dashboard_definition", "definition_version": "int",
        "is_default": "bool", "deleted_at": "datetime",
    },
}


# Names with a meaning somewhere in the synced data. They are never "unknown":
# storing e.g. is_deleted for a loan would tell the phone that it was deleted.
RESERVED_FIELDS = set(PROTECTED).union(
    *FIELD_SCHEMAS.values(),
    *(model.__table__.columns.keys() for model in SYNC_MODELS.values()))


def split_unknown_fields(table: str, fields: dict) -> tuple[dict, dict]:
    """Split fields into (to validate, unknown but safe to keep).

    A reserved or malformed name stays in the first part, where
    validate_fields rejects it."""
    known, extra = {}, {}
    for k, v in (fields or {}).items():
        unknown = (k not in RESERVED_FIELDS
                   and not hasattr(SYNC_MODELS.get(table), k)
                   and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k))
        (extra if unknown else known)[k] = v
    return known, extra


def _json_depth(value) -> int:
    children = (value.values() if isinstance(value, dict)
                else value if isinstance(value, list) else ())
    return 1 + max(map(_json_depth, children), default=0)


class ExtraFieldsError(ValueError):
    """Unknown fields that cannot be stored."""


def check_extra_fields(extra: dict) -> None:
    """Raise for values that are too large or could not be sent back as JSON."""
    try:
        size = len(json.dumps(extra, allow_nan=False, ensure_ascii=False).encode("utf-8"))
        depth = _json_depth(extra)
    except (ValueError, RecursionError):
        raise ExtraFieldsError("unknown fields are not valid JSON") from None
    if size > MAX_EXTRA_BYTES or depth > MAX_EXTRA_DEPTH:
        raise ExtraFieldsError(f"unknown fields exceed {MAX_EXTRA_BYTES} bytes "
                               f"or {MAX_EXTRA_DEPTH} levels")


def _extra_fields(session, table: str, record_ids: list) -> dict:
    """{record id: unknown fields} for the given records."""
    return {row.record_id: row.fields for row in session.query(SyncExtraFields).filter(
        SyncExtraFields.table_name == table,
        SyncExtraFields.record_id.in_(record_ids))}


def store_extra_fields(session, table: str, obj, extra: dict) -> None:
    """Merge unknown fields into the stored ones, in the caller's transaction."""
    if not extra:
        return
    row = session.get(SyncExtraFields, (table, obj.id))
    merged = {**(row.fields if row else {}), **extra}
    # Compare as JSON text: Python treats 1, 1.0 and True as equal.
    if row and json.dumps(merged) == json.dumps(row.fields):
        return
    check_extra_fields(merged)
    if row is None:
        row = SyncExtraFields(table_name=table, record_id=obj.id)
        session.add(row)
    row.user_id = obj.user_id
    row.fields = merged
    flag_modified(row, "fields")
    if hasattr(obj, "updated_at"):
        obj.updated_at = _utcnow()  # other devices must receive the change


def _norm_dt(dt):
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.replace(tzinfo=None)
    return dt


def parse_since(since):
    """Parse an ISO timestamp; naive UTC for comparisons."""
    if not since:
        return None
    if isinstance(since, datetime):
        return _norm_dt(since)
    try:
        return _norm_dt(datetime.fromisoformat(str(since).replace("Z", "+00:00")))
    except Exception:
        return None


def earlier_cursor(client, issued):
    """The client's cursor, but never later than the one the server issued."""
    client, issued = parse_since(client), parse_since(issued)
    return min(client, issued) if client and issued else issued or client


def _serialize(obj) -> dict:
    columns = TRIP_SYNC_FIELDS if isinstance(obj, Trip) else [c.name for c in obj.__table__.columns]
    out = {}
    for name in columns:
        v = getattr(obj, name)
        if isinstance(obj, Dashboard) and name == "id":
            try:
                v = canonical_dashboard_id(v)
            except ValueError:
                pass
        if isinstance(v, (datetime, date)):
            v = v.isoformat()
        out[name] = v
    return out


def coerce_fields(fields: dict) -> dict:
    """Convert ISO date strings into date objects (legacy helper; the v2
    path uses validate_fields instead)."""
    out = {}
    for k, v in (fields or {}).items():
        if k == "date" and isinstance(v, str):
            try:
                v = date.fromisoformat(v[:10])
            except ValueError:
                continue
        out[k] = v
    return out


def json_safe(fields: dict) -> dict:
    """JSON-serializable copy of fields (dates/datetimes -> ISO strings)."""
    out = {}
    for k, v in (fields or {}).items():
        if isinstance(v, (datetime, date)):
            v = v.isoformat()
        out[k] = v
    return out


def _get_user_rates(user_id: int) -> dict:
    try:
        return get_rates(get_settings(user_id))
    except Exception:
        # Fallback to defaults if settings unreadable
        return get_rates({})


# QA-01: derived *_eur fields a CREATE may never carry without their base
# amount/currency — otherwise the client-supplied aggregate would be trusted.
_DERIVED_PAIRS = {
    "expenses": (("amount", "amount_eur"),),
    "income": (("budgeted", "budgeted_eur"), ("actual", "actual_eur")),
    "savings": (("deposited", "deposited_eur"),),
    "savings_accounts": (("amount", "amount_eur"),),
    "loans": (("principal", "principal_eur"),),
    "holdings": (("cost_total", "cost_eur"),),
    "recurring": (("amount", "amount_eur"),),
    "trips": (("envelope_amount", "envelope_eur"),),
}


def with_currency(table: str, device: dict, server: dict) -> dict:
    """The device's side of a conflict. An amount that it sent without a currency is in
    the currency that the server row had at that time (``server``; empty means EUR), also
    if the row gets another one while the conflict is open."""
    currency = "envelope_currency" if table == "trips" else "currency"
    if (currency not in device and currency in server
            and any(device.get(base) is not None for base, _eur in _DERIVED_PAIRS.get(table, ()))):
        return {**device, currency: server[currency] or "EUR"}
    return device


def _reject_isolated_derived_eur(table: str, clean: dict) -> None:
    """Reject CREATE payloads carrying derived *_eur values without their
    base amount/currency (QA-01). The server computes *_eur itself; an
    isolated derived value would otherwise be stored unvalidated."""
    for base, eur in _DERIVED_PAIRS.get(table, ()):
        if eur in clean and base not in clean:
            raise ValueError(
                f"{eur} cannot be synced without {base} and currency — "
                "the server computes it from the base amount.")


def _recompute_derived_eur(table: str, clean: dict, rates: dict, existing=None) -> None:
    """Server-side recompute of derived *_eur fields via to_eur.

    Overwrites client-provided *_eur values so aggregates cannot be poisoned
    (T3-CURRENCY-004). Uses clean amount/currency when present, otherwise
    falls back to existing record's values for isolated *_eur updates.
    """
    try:
        currency = "envelope_currency" if table == "trips" else "currency"
        old = getattr(existing, currency, None) or "EUR"
        new = clean.get(currency) or "EUR"
        new_currency = existing is not None and currency in clean and new != old
        if existing is None:
            _reject_isolated_derived_eur(table, clean)
        elif table in ("income", "loans") and new_currency:
            # Amounts that share the row's currency but were not sent with another one
            # must keep their value, not just their number. A new currency without any
            # amount corrects the currency: then all of them keep their number.
            shared = ("budgeted", "actual", "rate")
            if table == "loans":
                fee_type = clean.get("early_repayment_surcharge_type",
                                     existing.early_repayment_surcharge_type)
                shared = ("principal",) if fee_type == "percent" else (
                    "principal", "early_repayment_surcharge_value")
            some_sent = bool(clean.keys() & set(shared))
            for k in shared:
                if some_sent and k not in clean and getattr(existing, k):
                    clean[k] = round(to_display(
                        to_eur(getattr(existing, k), old, rates), new, rates), 4)
        if table == "expenses":
            # amount -> amount_eur, with the rate of the expense's own day
            if not {"amount", "currency", "date", "amount_eur"} & clean.keys():
                return
            amt = clean.get("amount")
            if amt is None and existing is not None:
                amt = existing.amount
            if amt is None:
                return
            cur = clean.get("currency") or getattr(existing, "currency", None) or "EUR"
            day = clean.get("date") or getattr(existing, "date", None)
            # A repeated change must not give the same expense a new value
            # when the rate changed meanwhile, or conflict with itself.
            if (existing is not None and existing.amount_eur
                    and float(amt) == existing.amount
                    and cur == (existing.currency or "EUR")
                    and (day == existing.date or cur == "EUR")):
                clean["amount_eur"] = existing.amount_eur
                return
            clean["amount_eur"] = to_eur(
                float(amt), cur, {**rates, **rates_of_day(day)})
        elif table == "income":
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            for base, eur in (("budgeted", "budgeted_eur"), ("actual", "actual_eur")):
                bval = clean.get(base)
                if bval is None and existing is not None and (eur in clean or new_currency):
                    bval = getattr(existing, base, None)
                if (base in clean or "currency" in clean or eur in clean) and bval is not None:
                    clean[eur] = to_eur(float(bval), cur, rates)
            # hours*rate case: if hours/rate present, budgeted/actual derived from them?
            # For sync we treat budgeted/actual as authoritative; hours/rate are separate.
        elif table == "savings":
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            dep = clean.get("deposited")
            if dep is None and existing is not None and ("deposited_eur" in clean or new_currency):
                dep = getattr(existing, "deposited", None)
            if ("deposited" in clean or "currency" in clean or "deposited_eur" in clean) and dep is not None:
                clean["deposited_eur"] = to_eur(float(dep), cur, rates)
            # balance_eur is a derived chain on read, but if client sends it, recompute from deposited as best-effort
            # We leave balance_eur as validated value; recompute would need chain history.
        elif table == "savings_accounts":
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            amt = clean.get("amount")
            if amt is None and existing is not None and ("amount_eur" in clean or new_currency):
                amt = getattr(existing, "amount", None)
            if ("amount" in clean or "currency" in clean or "amount_eur" in clean) and amt is not None:
                clean["amount_eur"] = to_eur(float(amt), cur, rates)
        elif table == "loans":
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            p = clean.get("principal")
            if p is None and existing is not None and ("principal_eur" in clean or new_currency):
                p = getattr(existing, "principal", None)
            if ("principal" in clean or "currency" in clean or "principal_eur" in clean) and p is not None:
                clean["principal_eur"] = to_eur(float(p), cur, rates)
        elif table == "holdings":
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            ct = clean.get("cost_total")
            if ct is None and existing is not None and ("cost_eur" in clean or new_currency):
                ct = getattr(existing, "cost_total", None)
            if ("cost_total" in clean or "currency" in clean or "cost_eur" in clean) and ct is not None:
                # The same cost again keeps its value from the days of the buys.
                same = (existing is not None and existing.cost_eur
                        and float(ct) == existing.cost_total and cur == old)
                clean["cost_eur"] = existing.cost_eur if same else to_eur(float(ct), cur, rates)
        elif table == "recurring":
            # Mirrors the income/expenses treatment: the template's amount
            # converts through the user's rate table, never client trust.
            cur = clean.get("currency")
            if cur is None and existing is not None:
                cur = getattr(existing, "currency", "EUR")
            elif cur is None:
                cur = "EUR"
            amt = clean.get("amount")
            if amt is None and existing is not None and ("amount_eur" in clean or new_currency):
                amt = getattr(existing, "amount", None)
            if ("amount" in clean or "currency" in clean or "amount_eur" in clean) and amt is not None:
                clean["amount_eur"] = to_eur(float(amt), cur, rates)
        elif table == "trips":
            # The envelope joins the PATTERN-01 family: envelope_amount +
            # envelope_currency are the base; envelope_eur is server-computed
            # via to_eur, never trusted from the client. Both base columns are
            # nullable, so a base-less envelope write (legacy row with a NULL
            # base) hits the same 'amt is not None' guard as every other pair
            # and keeps the client value only when nothing can be recomputed.
            # A sent null is stored: no amount, and EUR like an empty currency.
            cur = clean.get("envelope_currency",
                            getattr(existing, "envelope_currency", None)) or "EUR"
            amt = clean.get("envelope_amount")
            if ("envelope_amount" not in clean and existing is not None
                    and ("envelope_eur" in clean or new_currency)):
                amt = getattr(existing, "envelope_amount", None)
            if ("envelope_amount" in clean or "envelope_currency" in clean
                    or "envelope_eur" in clean) and amt is not None:
                clean["envelope_eur"] = to_eur(float(amt), cur, rates)
    except (ValueError, TypeError) as e:
        # Propagate as validation error by raising; caller will handle
        raise ValueError(str(e))


def validate_fields(table: str, fields: dict, rates: dict | None = None,
                    taxonomy: dict | None = None):
    """Validate/coerce a change's fields against the table's schema.

    Returns (clean_fields, errors). Unknown fields (apply_changes splits off
    the ones that are safe to keep), server-managed fields, bad types,
    oversized strings, non-finite numbers, business-rule violations
    (>0, caps, enums), and currency mismatches are errors — nothing is
    silently dropped. When rates is provided, derived *_eur fields are
    overwritten server-side via to_eur (PATTERN-01). ``taxonomy`` is
    db.known_taxonomy of the user; without it only built-in categories pass.
    """
    schema = FIELD_SCHEMAS.get(table)
    if schema is None:
        return {}, ["unknown table"]
    clean, errors = {}, []
    if table == "savings" and "balance_eur" in (fields or {}):
        errors.append("balance_eur is server-derived and cannot be synced")
    for k, v in (fields or {}).items():
        if k in PROTECTED:
            errors.append(f"{k} is server-managed")
            continue
        spec = schema.get(k)
        if spec is None:
            errors.append(f"unknown field {k}")
            continue
        if v is None:
            # Nullable columns accept explicit nulls; anything else is a
            # type error so typos never silently erase data.
            if k in NULLABLE_FIELDS.get(table, set()):
                clean[k] = None
                continue
            errors.append(f"{k} must not be null")
            continue
        try:
            if spec == "date":
                clean[k] = date.fromisoformat(str(v)[:10])
                if not 1900 <= clean[k].year <= 2200:
                    errors.append(f"{k} must be in the years 1900 to 2200")
            elif spec == "str":
                s = str(v)
                s.encode("utf-8")  # a lone surrogate cannot be stored
                max_len = 120 if table == "dashboards" and k == "name" else STR_MAX
                if len(s) > max_len:
                    errors.append(f"{k} too long")
                    continue
                # Currency enum validation
                if k == "envelope_currency" and not s.strip():
                    clean[k] = ""  # means EUR, as for the readers
                elif k in ("currency", "envelope_currency"):
                    cur = s.strip().upper()
                    if cur not in SUPPORTED_CURRENCIES:
                        errors.append(f"unknown currency {cur}")
                        continue
                    clean[k] = cur
                elif k == "loan_payment_type":
                    if s not in ("regular", "early"):
                        errors.append("unknown loan_payment_type")
                        continue
                    clean[k] = s
                elif k == "income_type":
                    if s not in INCOME_TYPES:
                        errors.append("unknown income_type")
                        continue
                    clean[k] = s
                elif table == "dashboards" and k == "scope":
                    scope = s.strip().upper()
                    if scope not in ("PERSONAL", "HOUSEHOLD"):
                        errors.append("unknown dashboard scope")
                        continue
                    clean[k] = scope
                else:
                    clean[k] = s
            elif spec == "int":
                # v4: whole-number fields (loan term_months, payment_day)
                if table == "dashboards" and k == "household_id" and isinstance(v, bool):
                    errors.append(f"{k} invalid type")
                    continue
                if table == "dashboards" and k == "household_id":
                    try:
                        if not float(v).is_integer():
                            errors.append(f"{k} must be a whole number")
                            continue
                    except (TypeError, ValueError):
                        errors.append(f"{k} invalid type")
                        continue
                if table == "dashboards" and k == "definition_version":
                    if isinstance(v, bool) or not isinstance(v, int):
                        errors.append(f"{k} must be a whole number")
                        continue
                    if not 1 <= v <= MAX_DASHBOARD_DEFINITION_VERSION:
                        errors.append(f"{k} must be 1..{MAX_DASHBOARD_DEFINITION_VERSION}")
                        continue
                iv = int(v)
                if abs(iv) > 2147483647:
                    errors.append(f"{k} is out of range")
                    continue
                clean[k] = iv
            elif spec == "datetime":
                # Full timestamps (holdings.last_price_date)
                dtv = datetime.fromisoformat(str(v))
                if getattr(dtv, "tzinfo", None) is not None:
                    dtv = dtv.replace(tzinfo=None)
                clean[k] = dtv
            elif spec == "dashboard_definition":
                clean[k] = _validate_dashboard_definition(v)
            elif spec == "participants":
                if (not isinstance(v, list) or len(v) > 100 or any(
                        not isinstance(item, str) or len(item) > STR_MAX for item in v)):
                    errors.append("participants_json must be a list of short strings")
                    continue
                clean[k] = list(v)
            elif spec == "checklist":
                if (not isinstance(v, list) or len(v) > 100 or any(
                    not isinstance(item, dict) or set(item) - {"text", "done"} or
                    not isinstance(item.get("text", ""), str) or
                    len(item.get("text", "")) > STR_MAX or
                    not isinstance(item.get("done", False), bool) for item in v)):
                    errors.append("checklist_json must be a list of {text, done} items")
                    continue
                clean[k] = [{"text": item.get("text", ""),
                             "done": item.get("done", False)} for item in v]
            elif spec == "float":
                f = float(v)
                if not math.isfinite(f):
                    errors.append(f"{k} must be finite")
                    continue
                # Centralized business guards (PATTERN-01)
                # Expenses
                if table == "expenses":
                    if k == "amount":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "amount_eur":
                        # Will be overwritten via to_eur when rates available; still validate isolated value
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "loan_surcharge_eur":
                        if not (f >= 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be >= 0 and <= {MAX_AMOUNT:g}")
                            continue
                elif table == "income":
                    if k == "hours":
                        if not (f > 0 and f <= 744 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= 744")
                            continue
                    elif k == "rate":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k in ("budgeted", "actual"):
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k in ("budgeted_eur", "actual_eur"):
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                elif table == "savings":
                    if k == "target_eur":
                        if not (f > 0 and f <= MAX_SAVINGS_TARGET):
                            errors.append(f"{k} must be > 0 and <= {MAX_SAVINGS_TARGET:g}")
                            continue
                    elif k == "deposited":
                        if not (math.isfinite(f) and abs(f) > 0 and abs(f) <= MAX_AMOUNT):
                            errors.append(f"{k} must be != 0 and |value| <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "deposited_eur":
                        if not (abs(f) <= MAX_AMOUNT):
                            errors.append(f"{k} must be |value| <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "interest_rate":
                        if not (0 <= f <= 100):
                            errors.append(f"{k} must be >= 0 and <= 100")
                            continue
                elif table == "savings_accounts":
                    if k == "amount":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "amount_eur":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "annual_rate":
                        if not (0 <= f <= 100):
                            errors.append(f"{k} must be >= 0 and <= 100")
                            continue
                elif table == "loans":
                    if k == "principal":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "principal_eur":
                        if not (f > 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be > 0 and <= {MAX_AMOUNT:g}")
                            continue
                    elif k == "annual_rate":
                        if not (0 <= f <= 100):
                            errors.append(f"{k} must be >= 0 and <= 100")
                            continue
                    elif k == "early_repayment_surcharge_value":
                        if not (f >= 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be >= 0 and <= {MAX_AMOUNT:g}")
                            continue
                elif table == "holdings":
                    if k in ("quantity", "cost_total", "cost_eur", "last_price"):
                        if not (f >= 0 and f <= MAX_AMOUNT):
                            errors.append(f"{k} must be >= 0 and <= {MAX_AMOUNT:g}")
                            continue
                elif table == "trips":
                    if k in ("envelope_amount", "envelope_eur"):
                        if not (0 <= f <= MAX_AMOUNT):
                            errors.append(f"{k} must be >= 0 and <= {MAX_AMOUNT:g}")
                            continue
                clean[k] = f
            elif spec == "bool":
                # bool("false") is True — parse explicitly instead.
                if isinstance(v, bool):
                    clean[k] = v
                elif isinstance(v, str) and v.strip().lower() in ("1", "true", "yes", "on"):
                    clean[k] = True
                elif isinstance(v, str) and v.strip().lower() in ("0", "false", "no", "off"):
                    clean[k] = False
                elif isinstance(v, (int, float)) and v in (0, 1):
                    clean[k] = bool(v)
                else:
                    errors.append(f"{k} invalid type")
        except (TypeError, ValueError, OverflowError) as e:
            # Preserve business-guard messages; otherwise generic
            msg = str(e)
            if k == "definition_json" or "must be" in msg or "unknown" in msg:
                errors.append(msg if msg else f"{k} invalid type")
            else:
                errors.append(f"{k} invalid type")
    if table in ("expenses", "recurring"):
        known = taxonomy or CATEGORIES
        if "category" in clean:
            # The phone has a free text field for the category: no name means
            # "Uncategorized", and upper or lower case does not matter.
            cat = clean["category"].strip() or TAXONOMY_RESERVED_CATEGORY
            if cat not in known:
                cat = next((name for name in known
                            if name.casefold() == cat.casefold()), cat)
            sub = clean.get("subcategory") or ""
            # Accept legacy (old-taxonomy) names from syncing devices, unless
            # the user has an own category with that name.
            if (cat not in known or cat in CATEGORIES) and sub not in known.get(cat, ()):
                cat, sub = remap_category_subcategory(cat, sub)
            clean["category"], clean["subcategory"] = cat, sub
            if cat not in known:
                errors.append("unknown category")
        if clean.get("subcategory") and not any(
                clean["subcategory"] in subs for subs in known.values()):
            errors.append("unknown subcategory")
    if table == "savings_accounts":
        # goal_name is NOT NULL in the model: a create without it would raise
        # an IntegrityError (and a blank value makes the row invisible).
        if "goal_name" in clean and not str(clean["goal_name"]).strip():
            errors.append("goal_name must not be blank")
        if "status" in clean and clean["status"] not in ("active", "closed"):
            errors.append("unknown status")
    if table == "loans":
        if "status" in clean and clean["status"] not in ("active", "paid_off"):
            errors.append("unknown status")
        if ("early_repayment_surcharge_type" in clean
                and clean["early_repayment_surcharge_type"] not in ("fixed", "percent")):
            errors.append("unknown surcharge type")
        if "term_months" in clean and not (1 <= int(clean["term_months"]) <= 600):
            errors.append("term_months must be 1..600")
        if "payment_day" in clean and not (1 <= int(clean["payment_day"]) <= 28):
            errors.append("payment_day must be 1..28")
    if table == "holdings":
        # symbol is the phone's primary display key; a blank one would make
        # the row invisible in every portfolio view.
        if "symbol" in clean and not str(clean["symbol"]).strip():
            errors.append("symbol must not be blank")
    if table == "trips":
        for k in ("dest_currency", "envelope_currency"):
            if len(clean.get(k) or "") > 12:
                errors.append(f"{k} too long")
    if table == "budgets":
        if "year" in clean and not (2000 <= int(clean["year"]) <= 2100):
            errors.append("year must be 2000..2100")
        if "month" in clean and not (1 <= int(clean["month"]) <= 12):
            errors.append("month must be 1..12")
        if "budgeted_eur" in clean and float(clean["budgeted_eur"]) < 0:
            errors.append("budgeted_eur must be >= 0")
    if table == "recurring":
        if "due_day" in clean and clean["due_day"] is not None \
                and not (1 <= int(clean["due_day"]) <= 31):
            errors.append("due_day must be 1..31")
        if "start_month" in clean and clean["start_month"] is not None:
            sm = str(clean["start_month"])
            import re as _re
            if sm != "" and not _re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", sm):
                errors.append("start_month must be YYYY-MM or empty")
    if table == "dashboards":
        if "name" in clean and not str(clean["name"]).strip():
            errors.append("name must not be blank")
        if "household_id" in clean and clean["household_id"] is not None \
                and not (0 < clean["household_id"] <= 2147483647):
            errors.append("household_id must be a positive integer")
        if "definition_version" in clean and not 1 <= int(clean["definition_version"]) <= MAX_DASHBOARD_DEFINITION_VERSION:
            errors.append(f"definition_version must be 1..{MAX_DASHBOARD_DEFINITION_VERSION}")
    # Server-side recompute of derived EUR fields when rates are supplied
    if rates is not None and not errors:
        try:
            _recompute_derived_eur(table, clean, rates, existing=None)
        except ValueError as e:
            errors.append(str(e))
        return clean, errors
    return clean, errors


def fields_differ(server_record: dict, fields: dict) -> bool:
    """True when the device's field values differ from the server's."""
    for k, v in (fields or {}).items():
        if k in PROTECTED or k not in server_record:
            continue
        sv = server_record[k]
        if isinstance(v, (datetime, date)):
            v = v.isoformat()  # server_record holds ISO strings
        try:
            if float(sv) == float(v):
                continue
        except (TypeError, ValueError):
            pass
        if str(sv) != str(v):
            return True
    return False


def _dashboard_record_by_id(session, record_id):
    """Resolve one dashboard identity, rejecting ambiguous legacy aliases."""
    canonical_id = canonical_dashboard_id(record_id)
    matches = [dashboard for dashboard in session.query(Dashboard).all()
               if dashboard_id_matches(dashboard.id, canonical_id)]
    if len(matches) > 1:
        raise ValueError("dashboard id has ambiguous alternate representations")
    return canonical_id, (matches[0] if matches else None)


def create_record(user_id, table, record_id, fields, extra=None):
    """Create a record; returns (ok, final_id).

    Record ids are globally unique (primary keys). A requested id that is
    already owned by ANOTHER user is silently REMAPPED to a fresh id — the
    caller reports the mapping to the client — so probing foreign ids never
    reveals their existence and never crashes the sync."""
    import uuid as _uuid
    model = SYNC_MODELS.get(table)
    if not model:
        return False, None
    if table == "dashboards":
        record_id = canonical_dashboard_id(record_id)
    if table == "expenses" and _foreign_reference(user_id, fields):
        return False, None
    if any(k not in fields for k in REQUIRED_FIELDS.get(table, ())):
        return False, None
    if extra and not fields:
        return False, None  # never create an otherwise empty row
    # Server-side EUR recompute before persistence (PATTERN-01)
    try:
        rates = _get_user_rates(user_id)
        # Work on a copy so caller retains original
        fields = dict(fields)
        _recompute_derived_eur(table, fields, rates, existing=None)
    except ValueError:
        return False, None
    try:
        with get_session() as s:
            if table == "dashboards":
                record_id, existing = _dashboard_record_by_id(s, record_id)
            else:
                existing = s.query(model).filter(model.id == record_id).first()
            if existing is not None and existing.user_id == user_id:
                return False, None
            if table == "dashboards":
                try:
                    _normalize_dashboard_fields(s, user_id, fields)
                except (TypeError, ValueError):
                    return False, None
                if fields.get("deleted_at") is not None:
                    fields["is_default"] = False
            final_id = record_id if existing is None else str(_uuid.uuid4())
            obj = model(id=final_id, user_id=user_id)
            for k, v in fields.items():
                if k in PROTECTED:
                    continue
                if hasattr(obj, k):
                    setattr(obj, k, v)
            # Ensure soft-delete sentinel: missing is_deleted -> False (0) not NULL (T4-003).
            if hasattr(obj, "is_deleted") and "is_deleted" not in fields:
                obj.is_deleted = False
            if table in ("trips", "dashboards"):
                obj.revision = 1
            if table == "dashboards" and obj.is_default:
                _demote_dashboard_defaults(s, user_id, exclude_id=final_id)
            s.add(obj)
            store_extra_fields(s, table, obj, extra)
            log_audit(s, user_id, "CREATE", table, final_id,
                      {**fields, "via": "sync"})
    except IntegrityError:
        # e.g. a NOT NULL column the schema check missed — report this change
        # as failed instead of crashing the whole sync call.
        return False, None
    return True, final_id


def _foreign_reference(user_id, fields):
    """The first expense link that this user may not set, or None.

    A trip must exist. A loan or template may be missing: the phone can send
    the expense before the loan, or after its deletion."""
    with get_session() as s:
        if fields.get("trip_id") is not None and s.query(Trip.id).filter(
                Trip.id == str(fields["trip_id"]), Trip.user_id == user_id,
                Trip.deleted_at.is_(None)).first() is None:
            return "trip_id"
        for field, model in (("loan_id", Loan), ("rec_template_id", Recurring)):
            if fields.get(field) is not None and s.query(model.id).filter(
                    model.id == str(fields[field]),
                    model.user_id != user_id).first() is not None:
                return field
    return None


def _normalize_dashboard_fields(session, user_id, fields, existing=None):
    """Apply the caller's current household to a dashboard scope."""
    scope = str(fields.get("scope", getattr(existing, "scope", "PERSONAL"))).upper()
    household_id = fields.get("household_id", getattr(existing, "household_id", None))
    if scope == "PERSONAL" and "scope" in fields and "household_id" not in fields:
        household_id = None
    current_household = session.query(User.household_id).filter(
        User.id == user_id).scalar()
    if scope == "PERSONAL":
        if household_id is not None:
            raise ValueError("personal dashboards cannot reference a household")
        fields["scope"] = scope
        fields["household_id"] = None
        return
    if scope == "HOUSEHOLD":
        if current_household is None:
            raise ValueError("household dashboard requires household membership")
        if household_id is not None and int(household_id) != int(current_household):
            raise ValueError("dashboard household is not accessible")
        fields["scope"] = scope
        fields["household_id"] = int(current_household)
        return
    raise ValueError("unknown dashboard scope")


def _demote_dashboard_defaults(session, user_id, exclude_id=None):
    now = _utcnow()
    siblings = session.query(Dashboard).filter(
        Dashboard.user_id == user_id,
        Dashboard.id != exclude_id,
        Dashboard.is_default.is_(True),
        Dashboard.deleted_at.is_(None)).all()
    for sibling in siblings:
        sibling.is_default = False
        sibling.revision = int(sibling.revision or 0) + 1
        sibling.updated_at = now


def _dashboard_owned_by_other_user(user_id, record_id):
    """Shared boards are readable but remain owned by their creator."""
    with get_session() as s:
        _canonical_id, dashboard = _dashboard_record_by_id(s, record_id)
        if dashboard is None or int(dashboard.user_id) == int(user_id):
            return False
        household_id = s.query(User.household_id).filter(
            User.id == user_id).scalar()
        return (dashboard.scope == "HOUSEHOLD" and household_id is not None
                and int(dashboard.household_id) == int(household_id))


class ManagedEntryError(ValueError):
    """A change of an entry that another money flow on the PC owns."""


def check_managed_entry(session, table: str, obj, clean: dict) -> None:
    """Keep the rules of the desktop pages: the money, the day and the deletion
    of a savings entry, and everything of an income entry, belong to the flow
    that wrote it. Raise for such a change. Equal values are removed from
    ``clean``, so that a new exchange rate does not change the EUR value."""
    if table == "savings":
        from services.commands import _system_leg_owner
        owner = _system_leg_owner(session, obj.user_id, obj)
        owned = {"date", "deposited", "deposited_eur", "currency", "interest_rate"}
        if owner == "term deposit":
            owned.add("notes")  # it identifies the term deposit
    elif table == "income":
        from services.income_commands import _owned_by_other_flow
        owner = "interest or investment" if _owned_by_other_flow(obj) else None
        owned = set(FIELD_SCHEMAS["income"]) - {"is_deleted", "deleted_at"}
    else:
        return
    if owner is None:
        return
    deleted = not obj.is_deleted and (clean.get("is_deleted") or clean.get("deleted_at"))
    sent = {k: clean.pop(k) for k in owned & clean.keys()}
    if deleted or fields_differ(_serialize(obj), {
            k: v for k, v in sent.items() if not k.endswith("_eur")}):
        raise ManagedEntryError(
            f"This entry belongs to the {owner} flow of the PC app, so it "
            "cannot be changed or deleted here. Keep the version of the PC.")


def _apply_update(user_id, table, record_id, clean, since, extra=None, had_cursor=True):
    """Read-compare-write in ONE session/transaction (atomic). Without
    had_cursor, the version that the device edited is unknown. Returns
    None when the record does not exist for this user, {"updated": True}
    on success, or {"conflict": ..., "server": ...} when a conflict is
    detected and the change is NOT applied."""
    model = SYNC_MODELS[table]
    extra = extra or {}
    with get_session() as s:
        if table == "dashboards":
            record_id, obj = _dashboard_record_by_id(s, record_id)
            if obj is not None:
                obj = (s.query(Dashboard)
                       .filter(Dashboard.id == obj.id)
                       .with_for_update()
                       .first())
            if obj is not None and int(obj.user_id) != int(user_id):
                obj = None
        else:
            obj = (s.query(model)
                   .filter(model.id == record_id, model.user_id == user_id)
                   .with_for_update()
                   .first())
        if obj is None:
            return None
        # Server-side EUR recompute using user's rates and existing values
        sent_names = list(clean)
        try:
            rates = _get_user_rates(user_id)
            # Ensure clean is not mutated unexpectedly for caller; work on copy then assign back
            _recompute_derived_eur(table, clean, rates, existing=obj)
        except ValueError as e:
            # Treat recompute failure as a validation failure: do not apply
            return {"error": str(e)}
        server_record = {**_extra_fields(s, table, [obj.id]).get(obj.id, {}),
                         **_serialize(obj)}

        def conflict():
            # Without what was calculated here from this version of the row, for example
            # its budget in a new currency: "Keep mine" calculates it from the newest one.
            sent = {**{k: clean[k] for k in sent_names if k in clean}, **extra}
            return {"conflict": json_safe(sent),
                    "server": json_safe(server_record)}

        # A device retries a change when the response was lost. Its cursor has
        # already advanced, so the timestamp check below would let it through.
        # The retry can carry more fields if the user edited again meanwhile.
        # EUR values are ignored because rates can change between retries.
        def base_fields(fields):
            return {k: v for k, v in (fields or {}).items()
                    if not (k.endswith("_eur") and k in FIELD_SCHEMAS[table])}
        open_conflicts = s.query(SyncConflict).filter(
            SyncConflict.user_id == user_id,
            SyncConflict.table_name == table,
            SyncConflict.record_id == record_id,
            SyncConflict.resolved.is_(False)).all()
        sent = base_fields(json_safe({**clean, **extra}))
        known = [base_fields(c.device_value) for c in open_conflicts]
        if any(k and k.items() <= sent.items() for k in known):
            result = conflict()  # a PC from before NJO-174 recorded the calculated fields too
            result["recorded"] = sent in known or base_fields(result["conflict"]) in known
            return result
        if table in ("loans", "holdings") and obj.deleted_at is not None:
            if clean.get("deleted_at") is not None:
                store_extra_fields(s, table, obj, extra)
                return {"updated": True}
            return conflict()
        # Resurrection gate (T4-003): a soft-deleted row must NOT be
        # undeleted by a device push. If the stored row is tombstoned and the
        # incoming change carries an explicitly falsy is_deleted (the
        # deleted->live transition), treat it as a conflict so it lands in
        # sync_conflicts for manual resolution instead of silently reviving
        # deleted data. Updates that omit is_deleted, and re-affirming
        # is_deleted=true, still apply as today; the cursor-based conflict
        # check below is untouched.
        if (getattr(obj, "is_deleted", False)
                and clean.get("is_deleted") is False):
            return conflict()
        if (hasattr(obj, "deleted_at") and obj.deleted_at is not None
                and clean.get("deleted_at") is None
                and "deleted_at" in clean):
            return conflict()
        # Dashboards are always sent in full, and a deleted one can take an edit.
        deleted = table != "dashboards" and bool(
            getattr(obj, "is_deleted", False) or getattr(obj, "deleted_at", None))
        if (deleted and not clean.get("is_deleted") and clean.get("deleted_at") is None
                and fields_differ(server_record, {**clean, **extra})):
            return conflict()
        refused = conflict()  # before the check removes fields from clean
        try:
            check_managed_entry(s, table, obj, clean)
        except ManagedEntryError:
            return refused  # the device gets the row again, like every conflict
        if table == "dashboards":
            try:
                _normalize_dashboard_fields(s, user_id, clean, existing=obj)
            except (TypeError, ValueError) as e:
                return {"error": str(e)}
            if obj.deleted_at is not None or clean.get("deleted_at") is not None:
                clean["is_default"] = False
        server_updated = _norm_dt(getattr(obj, "updated_at", None))
        # The device has the row, so it saw it at its creation or later. A new row
        # gets both times one after the other.
        created = _norm_dt(getattr(obj, "created_at", None)) or datetime.min
        after_creation = created + timedelta(seconds=1)
        if not had_cursor and since != server_updated:  # equal: the edit of this phone (base)
            since = min(since or after_creation, after_creation)
            # The entry was created on another PC whose clock is ahead (NJO-171).
            if server_updated is not None and server_updated < created - timedelta(seconds=1):
                since = datetime.min
        changed_on_server = server_updated is not None and server_updated > since
        if changed_on_server and fields_differ(server_record, {**clean, **extra}):
            return conflict()
        if table == "dashboards" and clean.get("is_default") is True:
            _demote_dashboard_defaults(s, user_id, exclude_id=obj.id)
        if table == "expenses":
            money_before = (obj.amount, obj.currency, obj.date)
        if table == "holdings":
            scale_holding_lots(s, obj, clean)
        for k, v in clean.items():
            if k in PROTECTED or not hasattr(obj, k):
                continue
            setattr(obj, k, v)
        store_extra_fields(s, table, obj, extra)
        if table == "trips" and clean.get("deleted_at") is not None:
            now = _utcnow()
            s.query(Expense).filter(
                Expense.user_id == user_id, Expense.trip_id == record_id
            ).update({Expense.trip_id: None, Expense.updated_at: now},
                     synchronize_session=False)
        if table in ("trips", "dashboards"):
            obj.revision = int(obj.revision or 0) + 1
            obj.updated_at = _utcnow()
        log_audit(s, user_id, "UPDATE", table, record_id,
                  {**clean, "via": "sync"})
        result = {"updated": True, "deleted": deleted}
        if server_updated is not None:
            # The base for an edit that the user makes during this sync. If the row had
            # changed before, with the same values, the device still shows the old version:
            # its own new row, or the one of the base that it already has (None). An edit
            # without a new value does not change updated_at.
            s.flush()
            base = (max(_norm_dt(obj.updated_at), since if had_cursor else datetime.min)
                    if not changed_on_server
                    else after_creation if created > since else None)
            result["base"] = base and base.isoformat()
        if (table == "expenses" and money_before != (obj.amount, obj.currency, obj.date)
                and uses_latest_rate(obj.currency, obj.date)):
            result["latest_rate"] = True
    return result


def prepare_device_sync(user_id: int, device_id: str) -> tuple[datetime | None, set[datetime]]:
    """Repair future cursors for the PC, then read the authenticated device's current state."""
    with get_session() as session:
        forget_future_cursors(session=session)
        return device_cursor_state(session, user_id, device_id)


def apply_device_changes(user_id: int, changes: list, last_sync: datetime | None) -> dict:
    """Apply a phone's changes and invalidate cached desktop readers when data changed."""
    result = apply_changes(user_id, changes, last_sync)
    if result.get("applied") or result.get("conflicts"):
        bump_data_revision(user_id, include_household=True)
    return result


def start_device_snapshot(device_id: str) -> datetime:
    """Reserve the time used to bound the outgoing snapshot."""
    return new_sync_cursor(device_id)


def complete_device_snapshot(device_id: str, cursor: datetime) -> None:
    """Record the issued cursor and refresh pairing expiry after the last page."""
    touch_device_sync(device_id, cursor)


def apply_changes(user_id: int, changes: list, since=None) -> dict:
    """Apply a device's changes (validated, atomically, conflict-checked).

    since = the device's server-recorded last_sync_at (datetime or ISO). A
    change can carry an earlier ``base`` cursor. Its ``had_cursor`` is False if the
    device had no cursor of this server when the user made the edit.
    Returns {"applied": [...], "conflicts": [...], "failed": [...]} and "resend",
    the rows that the device must get again (see snapshot_page).
    """
    since = parse_since(since)
    applied, conflicts, failed, resend = [], [], [], []
    # Fetch rates once for this user's sync batch (PATTERN-01)
    try:
        rates = _get_user_rates(user_id)
    except Exception:
        rates = get_rates({})
    taxonomy = known_taxonomy(user_id)
    for ch in (changes or [])[:MAX_CHANGES]:
        table = ch.get("table")
        # A lone surrogate can be neither stored nor sent back.
        rid = str(ch.get("id") or "").encode("utf-8", "replace").decode()
        if len(rid) > 64:  # the desktop pages read at most 64 characters
            failed.append({"id": rid, "table": table, "error": "id too long"})
            continue
        if table not in SYNC_MODELS or not rid:
            failed.append({"id": rid, "table": table,
                           "error": "unknown table or missing id"})
            continue
        if table == "dashboards":
            try:
                rid = canonical_dashboard_id(rid)
            except ValueError as exc:
                failed.append({"id": rid, "table": table,
                               "error": str(exc)})
                continue
        known, extra = split_unknown_fields(table, ch.get("fields") or {})
        clean, errors = validate_fields(table, known, rates=rates, taxonomy=taxonomy)
        try:
            check_extra_fields(extra)
        except ValueError as exc:
            errors.append(str(exc))
        if errors:
            failed.append({"id": rid, "table": table,
                           "error": "; ".join(errors)})
            continue
        foreign = _foreign_reference(user_id, clean) if table == "expenses" else None
        if foreign:
            failed.append({"id": rid, "table": table,
                           "error": f"{foreign} does not belong to this user"})
            continue
        try:
            if table == "dashboards" and _dashboard_owned_by_other_user(user_id, rid):
                failed.append({"id": rid, "table": table,
                               "error": "dashboard is owned by another household member"})
                continue
            res = _apply_update(user_id, table, rid, clean,
                                earlier_cursor(ch.get("base"), since), extra,
                                had_cursor=ch.get("had_cursor", since is not None))
        except ValueError as exc:
            failed.append({"id": rid, "table": table, "error": str(exc)})
            continue
        if res is None:
            try:
                ok, final_id = create_record(user_id, table, rid, clean, extra)
            except ValueError as exc:
                failed.append({"id": rid, "table": table, "error": str(exc)})
                continue
            if not ok:
                # r24 bugfix: create rejections were laundered into
                # 'applied' with status='failed' — devices could believe a
                # record exists when it does not. They must surface here.
                failed.append({"id": rid, "table": table,
                               "error": "create rejected"})
                continue
            entry = {"id": rid, "table": table, "status": "created"}
            if final_id != rid:
                entry["new_id"] = final_id  # id remapped for this client
            if table == "expenses" and clean.get("amount") is not None and uses_latest_rate(
                    clean.get("currency") or "EUR", clean.get("date")):
                entry["latest_rate"] = True  # no rate of that day
            applied.append(entry)
        elif "conflict" in res:
            if not res.get("recorded"):
                add_sync_conflict(user_id, table, rid,
                                  res["conflict"], res["server"])
            conflicts.append({"id": rid, "table": table})
            resend.append({"id": rid, "table": table})
        elif "error" in res:
            failed.append({"id": rid, "table": table, "error": res["error"]})
        else:
            entry = {"id": rid, "table": table, "status": "updated"}
            if "base" in res:
                entry["base"] = res["base"]
            if res.get("latest_rate"):
                entry["latest_rate"] = True
            applied.append(entry)
            if res.get("deleted"):
                resend.append({"id": rid, "table": table})
    return {"applied": applied, "conflicts": conflicts, "failed": failed, "resend": resend}


def snapshot_page(user_id: int, since=None, limit: int = SNAPSHOT_LIMIT,
                  after=None, until=None, resend=()):
    """One stable keyset page plus the next per-table cursor.

    ``until`` freezes timestamped membership. Rows changed after that instant
    are intentionally delivered by the next sync because the device cursor is
    advanced to ``until``, never to the end of a multi-request transfer.

    Rows from just before ``since`` are sent again (SNAPSHOT_OVERLAP).

    The rows of ``resend`` (from apply_changes: conflicts, and accepted edits of deleted
    rows) are sent even if they did not change after ``since``: the device can show its
    own version, because its cursor passed the server's change while the edit waited
    (NJO-123, NJO-156). ``updated_at`` stays, so the edits of other devices do not conflict.

    Loans, holdings and dashboards are always sent in full, so a device that
    lost a response still receives every row and deletion.
    """
    out = {}
    truncated = False
    since = parse_since(since)
    until = parse_since(until)
    after = after or {}
    next_after = dict(after)
    for table, model in SYNC_MODELS.items():
        stamp_col = getattr(model, "updated_at", None)
        has_stamp = (stamp_col is not None
                     and table not in ("loans", "holdings", "dashboards"))
        id_col = model.id
        with get_session() as s:
            if table == "dashboards":
                household_id = s.query(User.household_id).filter(
                    User.id == user_id).scalar()
                visible = Dashboard.user_id == user_id
                if household_id is not None:
                    visible = or_(visible, and_(
                        Dashboard.scope == "HOUSEHOLD",
                        Dashboard.household_id == household_id))
                qq = s.query(model).filter(visible).order_by(id_col.asc())
            else:
                qq = (s.query(model).filter(model.user_id == user_id)
                      .order_by(id_col.asc()))
            again = id_col.in_([r["id"] for r in resend if r["table"] == table])
            if since is not None and has_stamp:
                qq = qq.filter(or_(stamp_col > since - SNAPSHOT_OVERLAP, again))
            if until is not None and has_stamp:
                # A row of a PC whose clock ran ahead can be later than ``until`` (NJO-177).
                qq = qq.filter(or_(stamp_col <= until, again))
            if after.get(table) is not None:
                qq = qq.filter(id_col > after[table])
            rows = qq.limit(limit + 1).all()
            page = rows[:limit]
            extras = _extra_fields(s, table, [r.id for r in page])
        out[table] = [{**extras.get(r.id, {}), **_serialize(r)} for r in page]
        if page:
            next_after[table] = str(page[-1].id)
        if len(rows) > limit:
            truncated = True
    return out, truncated, next_after


def snapshot(user_id: int, since=None, limit: int = SNAPSHOT_LIMIT):
    """All syncable records changed since `since` (None = everything).

    Returns (out, truncated): truncated=True when any table hit the limit.
    """
    out, truncated, _next = snapshot_page(user_id, since, limit)
    return out, truncated
