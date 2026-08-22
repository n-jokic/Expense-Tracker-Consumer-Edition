/**
 * Sync client primitives (mobile Phase 2, Sync v3).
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

export type BootstrapJson = {
  user_id: number;
  protocol_version: number;
  revision: number;
  settings: Record<string, unknown>;
  rates: Record<string, number>;
  taxonomy: { categories: string[]; subcategories: Record<string, string[]> };
  server_time: string;
};

export type ChangeInput = {
  table: string;
  id: string;
  fields: Record<string, unknown>;
};

export type SyncRequestJson = {
  since: string | null;
  schema_version: number;
  changes: Array<{ table: string; id: string; fields: Record<string, unknown> }>;
};

/** Strict-ish parse: throws with the missing key named. */
export function parseBootstrap(raw: unknown): BootstrapJson {
  const b = (raw ?? {}) as Record<string, unknown>;
  for (const k of ["user_id", "revision", "settings", "rates", "taxonomy", "server_time"]) {
    if (!(k in b)) throw new Error(`bootstrap missing ${k}`);
  }
  const tax = b.taxonomy as { categories?: unknown; subcategories?: unknown };
  if (!Array.isArray(tax?.categories)) {
    throw new Error("bootstrap taxonomy.categories must be an array");
  }
  return {
    user_id: Number(b.user_id),
    protocol_version: Number(b.protocol_version ?? 0),
    revision: Number(b.revision),
    settings: (b.settings ?? {}) as Record<string, unknown>,
    rates: (b.rates ?? {}) as Record<string, number>,
    taxonomy: {
      categories: tax.categories as string[],
      subcategories: (tax.subcategories ?? {}) as Record<string, string[]>,
    },
    server_time: String(b.server_time),
  };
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
};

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
  };
}
