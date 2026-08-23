/**
 * RN-side transport for Sync v3. Thin fetch wrapper over the pure
 * primitives in core/sync.ts; token persistence is the store's job.
 * Transport policy lives in mobile/sync-transport.md.
 */
import { parseBootstrap, summarizeSyncResult, type BootstrapJson, type ChangeInput } from "../core/src/sync";

export const PROTOCOL_VERSION = 3;

function normalizeUrl(url: string): string {
  return url.trim().replace(/\/+$/, "");
}

export async function pair(
  baseUrl: string,
  code: string,
): Promise<{ token: string; user_id: number }> {
  const res = await fetch(normalizeUrl(baseUrl) + "/api/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim(), device_name: "Phone" }),
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`pairing failed (${res.status}): ${detail.slice(0, 200)}`);
  }
  return (await res.json()) as { token: string; user_id: number };
}

export async function getBootstrap(
  baseUrl: string,
  token: string,
): Promise<BootstrapJson> {
  const res = await fetch(normalizeUrl(baseUrl) + "/api/v2/bootstrap", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error(`bootstrap failed (${res.status})`);
  return parseBootstrap(await res.json());
}

export type ConflictJson = {
  id: number;
  table_name: string;
  record_id: string;
  device_value: Record<string, unknown> | null;
  server_value: Record<string, unknown> | null;
  created_at: string;
};

export async function listConflicts(
  baseUrl: string,
  token: string,
): Promise<ConflictJson[]> {
  const res = await fetch(normalizeUrl(baseUrl) + "/api/v2/conflicts?resolved=false", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error(`conflict list failed (${res.status})`);
  const json = (await res.json()) as { conflicts?: ConflictJson[] };
  return Array.isArray(json.conflicts) ? json.conflicts : [];
}

export async function resolveConflict(
  baseUrl: string,
  token: string,
  conflictId: number,
  choice: "device" | "server",
): Promise<{ resolved: boolean; applied: boolean }> {
  const res = await fetch(
    normalizeUrl(baseUrl) + `/api/v2/conflicts/${conflictId}/resolve`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ choice }),
    },
  );
  if (!res.ok) throw new Error(`resolve failed (${res.status})`);
  return (await res.json()) as { resolved: boolean; applied: boolean };
}

export type PushOutcome = {
  applied: number;
  conflicts: number;
  failed: number;
  failedIds: string[];
  /** Raw applied entries for precise outbox acks. */
  appliedEntries: Array<{ table: string; id: string }>;
  /** Server-side id remaps (create collided with another user's id). */
  newIdMap: Array<{ table: string; from: string; to: string }>;
  truncated: boolean;
  snapshot: Record<string, unknown>;
};

export async function pushChanges(
  baseUrl: string,
  token: string,
  changes: ChangeInput[],
  since: string | null,
): Promise<PushOutcome> {
  const body = {
    since,
    schema_version: PROTOCOL_VERSION,
    changes: changes.map((c) => ({ table: c.table, id: c.id, fields: c.fields })),
  };
  const res = await fetch(normalizeUrl(baseUrl) + "/api/v2/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  if (res.status === 426) {
    throw new Error("schema version mismatch — update the PC app or the phone app");
  }
  if (!res.ok) throw new Error(`sync failed (${res.status})`);
  const json = (await res.json()) as Record<string, unknown>;
  const rawApplied = Array.isArray(json.applied) ? json.applied : [];
  const appliedEntries = rawApplied
    .map((a) => a as Record<string, unknown>)
    .filter((a) => typeof a.table === "string" && typeof a.id === "string")
    .map((a) => ({ table: a.table as string, id: a.id as string }));
  const newIdMap = rawApplied
    .map((a) => a as Record<string, unknown>)
    .filter((a) => typeof a.id === "string" && typeof a.new_id === "string")
    .map((a) => ({ table: a.table as string, from: a.id as string, to: a.new_id as string }));
  return {
    ...summarizeSyncResult(json),
    appliedEntries,
    newIdMap,
    truncated: json.truncated === true,
    snapshot: (json.snapshot ?? {}) as Record<string, unknown>,
  };
}

export type PullPageResult = {
  snapshot: Record<string, unknown>;
  pages: number;
  newIdMap: Array<{ table: string; from: string; to: string }>;
};

/** Pull until the server says the snapshot is complete (truncation paging). */
export async function pullAll(
  baseUrl: string,
  token: string,
  maxPages = 8,
): Promise<PullPageResult> {
  let merged: Record<string, unknown> = {};
  let newIdMap: Array<{ table: string; from: string; to: string }> = [];
  let pages = 0;
  for (let i = 0; i < Math.max(1, maxPages); i++) {
    const r = await pushChanges(baseUrl, token, [], null);
    pages++;
    for (const [t, rows] of Object.entries(r.snapshot)) {
      merged[t] = [...((merged[t] as unknown[]) ?? []), ...((rows as unknown[]) ?? [])];
    }
    newIdMap = [...newIdMap, ...r.newIdMap];
    if (!r.truncated) return { snapshot: merged, pages, newIdMap };
  }
  return { snapshot: merged, pages, newIdMap };
}
