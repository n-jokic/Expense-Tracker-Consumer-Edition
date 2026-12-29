/**
 * Sync client primitives (mobile Phase 2, Sync v4).
 *
 * Pure functions only — no fetch, no storage. The RN shell owns transport
 * and token persistence; these builders/parsers are pinned against REAL
 * API traffic captured in protocol/golden/sync.json.
 *
 * Semantics pinned by fixtures:
 *  - server recomputes derived *_eur from base+currency (client value is
 *    ignored when plausible, rejected when out of range);
 *  - snapshot rows are plain dicts with ISO date strings and null-able
 *    fields exactly as the ORM serializes them.
 */

export type BudgetJson = { year: number; month: number; category: string; subcategory: string; budgeted_eur: number };

export type BootstrapJson = {
  user_id: number;
  household_id?: number | null;
  household_membership?: string;
  protocol_version: number;
  revision: number;
  settings: Record<string, unknown>;
  rates: Record<string, number>;
  taxonomy: { categories: string[]; subcategories: Record<string, string[]> };
  /** Category budgets of all months, read-only on the phone. An older PC does not send them. */
  budgets?: BudgetJson[];
  server_time: string;
};

export const MOBILE_PROTOCOL_VERSION = 4;

export type ChangeInput = {
  table: string;
  id: string;
  fields: Record<string, unknown>;
  /** Sync cursor the phone had stored when the user made this edit. */
  base?: string;
};

export type SyncRequestJson = {
  since: string | null;
  schema_version: number;
  changes: Array<{ table: string; id: string; fields: Record<string, unknown> }>;
};

/** Strict-ish parse: throws with the missing key named. */
export function parseBootstrap(raw: unknown): BootstrapJson {
  const b = (raw ?? {}) as Record<string, unknown>;
  for (const k of ["user_id", "protocol_version", "revision", "settings", "rates", "taxonomy", "server_time"]) {
    if (!(k in b)) throw new Error(`bootstrap missing ${k}`);
  }
  const protocolVersion = Number(b.protocol_version);
  if (!Number.isInteger(protocolVersion) || protocolVersion !== MOBILE_PROTOCOL_VERSION) {
    throw new Error(`bootstrap protocol_version mismatch: expected ${MOBILE_PROTOCOL_VERSION}, received ${String(b.protocol_version)}`);
  }
  const tax = b.taxonomy as { categories?: unknown; subcategories?: unknown };
  if (!Array.isArray(tax?.categories)) {
    throw new Error("bootstrap taxonomy.categories must be an array");
  }
  const householdId = b.household_id == null ? null : Number(b.household_id);
  if (householdId !== null && (!Number.isInteger(householdId) || householdId <= 0)) {
    throw new Error("bootstrap household_id must be a positive integer or null");
  }
  const parsed: BootstrapJson = {
    user_id: Number(b.user_id),
    protocol_version: protocolVersion,
    revision: Number(b.revision),
    settings: (b.settings ?? {}) as Record<string, unknown>,
    rates: (b.rates ?? {}) as Record<string, number>,
    taxonomy: {
      categories: tax.categories as string[],
      subcategories: (tax.subcategories ?? {}) as Record<string, string[]>,
    },
    server_time: String(b.server_time),
  };
  if ("household_id" in b) parsed.household_id = householdId;
  if (Array.isArray(b.budgets)) parsed.budgets = b.budgets as BudgetJson[];
  if (typeof b.household_membership === "string") {
    parsed.household_membership = b.household_membership;
  }
  return parsed;
}

/** Build a /api/v2/sync body. since=null means first sync. */
export function buildSyncRequest(
  changes: ChangeInput[],
  since: string | null,
  schemaVersion: number,
): SyncRequestJson {
  return {
    since,
    schema_version: schemaVersion,
    changes: changes.map((c) => ({ table: c.table, id: c.id, fields: c.fields })),
  };
}

export type SnapshotRow = { id: string } & Record<string, unknown>;
export type SyncSnapshot = Record<string, SnapshotRow[]>;

/** Flatten a snapshot into per-table upsert plans (order-stable). */
export function planSnapshotMerge(
  snap: SyncSnapshot,
): Array<{ table: string; id: string; row: SnapshotRow }> {
  const out: Array<{ table: string; id: string; row: SnapshotRow }> = [];
  for (const table of Object.keys(snap)) {
    for (const row of snap[table] ?? []) {
      if (row && typeof row.id === "string") {
        out.push({ table, id: row.id, row });
      }
    }
  }
  return out;
}

export type SyncResultSummary = {
  applied: number;
  conflicts: number;
  failed: number;
  failedIds: string[];
  /** Entries that the server rejected, with its reason. They stay queued. */
  failedEntries: RejectedEntry[];
};

export type RejectedEntry = { table: string; id: string; error: string };

/** Summarize a /api/v2/sync response envelope. */
export function summarizeSyncResult(raw: unknown): SyncResultSummary {
  const r = (raw ?? {}) as Record<string, unknown>;
  const arr = (k: string): unknown[] => (Array.isArray(r[k]) ? (r[k] as unknown[]) : []);
  const failed = arr("failed");
  return {
    applied: arr("applied").length,
    conflicts: arr("conflicts").length,
    failed: failed.length,
    failedIds: failed
      .map((f) => ((f as Record<string, unknown>) ?? {}).id)
      .filter((v): v is string => typeof v === "string"),
    failedEntries: failed
      .map((f) => (f as Record<string, unknown>) ?? {})
      .filter((f) => typeof f.id === "string" && typeof f.table === "string")
      .map((f) => ({ table: f.table as string, id: f.id as string, error: String(f.error ?? "rejected") })),
  };
}
