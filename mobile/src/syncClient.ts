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
  return {
    ...summarizeSyncResult(json),
    appliedEntries,
    snapshot: (json.snapshot ?? {}) as Record<string, unknown>,
  };
}
