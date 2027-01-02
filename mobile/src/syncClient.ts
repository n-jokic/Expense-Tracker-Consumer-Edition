/**
 * RN-side transport for Sync v4. Thin fetch wrapper over the pure
 * primitives in core/sync.ts; token persistence is the store's job.
 * Transport policy lives in mobile/sync-transport.md.
 */
import type { AppliedEntry } from "../core/src/conversion.ts";
import { parseBootstrap, summarizeSyncResult, type BootstrapJson, type ChangeInput, type RejectedEntry } from "../core/src/sync.ts";

export const PROTOCOL_VERSION = 4;
/** Sent as `since` until the phone has stored a cursor: send everything. */
const NOTHING_STORED = "1970-01-01T00:00:00";

/** The native HTTPS request that accepts only the certificate with this SHA-256. */
export type PinnedRequest = (
  url: string, method: string, headers: Record<string, string>, body: string | null, fingerprint: string,
) => Promise<{ status: number; body: string }>;

let pinnedRequest: PinnedRequest | null = null;

/** Set once at app start. Without it, HTTPS addresses are refused. */
export function setPinnedRequest(request: PinnedRequest | null): void {
  pinnedRequest = request;
}

/** No answer from the PC. Every other error is a problem that a better connection does not solve. */
export class CannotReachPc extends Error {}

function cannotReach(address: string, error: unknown): CannotReachPc {
  const detail = error instanceof Error ? error.message : String(error);
  return new CannotReachPc(`Cannot reach the PC at ${address}. The phone and the PC must be in the same network: ` +
    `turn on Wi-Fi, turn off mobile data and any VPN, and check that the PC app is running. (${detail})`);
}

/**
 * All requests to the PC. An HTTPS address ends with "#" and the certificate
 * fingerprint from the pairing QR code; there is no other way to trust the
 * certificate, and never a fallback to HTTP.
 */
async function send(
  baseUrl: string,
  path: string,
  init: { method?: string; headers: Record<string, string>; body?: string },
): Promise<Response> {
  const [address = "", fingerprint = ""] = baseUrl.trim().split("#");
  const url = address.replace(/\/+$/, "") + path;
  if (new URL(url).protocol !== "https:") {
    return fetch(url, init).catch((error: unknown) => {
      // Android blocks plain HTTP in a release build of this app.
      if (!/cleartext|security policy/i.test(String(error))) throw cannotReach(address, error);
      throw new Error("The PC still uses plain HTTP, and this app allows only HTTPS. Update and restart the PC app, then scan a new QR code");
    });
  }
  if (!/^[0-9a-f]{64}$/.test(fingerprint)) {
    throw new Error("This HTTPS address has no certificate. Scan the pairing QR code of the PC");
  }
  if (!pinnedRequest) throw new Error("This build of the phone app cannot sync over HTTPS. Install a new Android build");
  try {
    const { status, body } = await pinnedRequest(url, init.method ?? "GET", init.headers, init.body ?? null, fingerprint);
    return new Response(body, { status });
  } catch (error) {
    if ((error as { code?: unknown }).code !== "ERR_CERTIFICATE_CHANGED") throw cannotReach(address, error);
    throw new Error("The PC has another certificate than at pairing, so nothing was sent. If you reinstalled the PC app or moved its data, pair again");
  }
}

/**
 * Parse the project API error envelope the server emits on EVERY failure:
 *   {"error": {"code": "...", "message": "...", "details": {...}|null}}
 * (contract: server/desktop/contracts.py ErrorResponse; mirrored by api.py).
 * Malformed bodies degrade to HTTP_<status> instead of crashing the caller.
 */
async function readError(
  res: Response,
): Promise<{ code: string; message: string; details: Record<string, unknown> | null }> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  type Envelope = { error?: { code?: unknown; message?: unknown; details?: unknown } };
  const err = (body as Envelope | null)?.error;
  return {
    code: typeof err?.code === "string" ? err.code : `HTTP_${res.status}`,
    message: typeof err?.message === "string" ? err.message : `request failed (${res.status})`,
    details: (err?.details ?? null) as Record<string, unknown> | null,
  };
}

export async function pair(
  baseUrl: string,
  code: string,
): Promise<{ token: string; user_id: number }> {
  const res = await send(baseUrl, "/api/pair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim(), device_name: "Phone" }),
  });
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`pairing failed (${res.status}) ${e.code}: ${e.message}`);
  }
  return (await res.json()) as { token: string; user_id: number };
}

export async function getBootstrap(
  baseUrl: string,
  token: string,
): Promise<BootstrapJson> {
  const res = await send(baseUrl, "/api/v2/bootstrap", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`bootstrap failed (${res.status}) ${e.code}: ${e.message}`);
  }
  return parseBootstrap(await res.json());
}

export type ConflictJson = {
  id: number;
  table_name: string;
  record_id: string;
  device_value: Record<string, unknown> | null;
  /** The entry as the PC had it when it sent this list. An older PC sends it as it was at the conflict. */
  server_value: Record<string, unknown> | null;
  created_at: string;
  /** Names both versions. An older PC sends none. */
  revision?: string;
};

export async function listConflicts(
  baseUrl: string,
  token: string,
): Promise<ConflictJson[]> {
  const res = await send(baseUrl, "/api/v2/conflicts?resolved=false", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`conflict list failed (${res.status}) ${e.code}: ${e.message}`);
  }
  const json = (await res.json()) as { conflicts?: ConflictJson[] };
  return Array.isArray(json.conflicts) ? json.conflicts : [];
}

/** `conflict` is the one that the user saw. `resolved` is false if the choice was already made
 *  elsewhere, for example on the PC. `changed`: the PC changed the entry after the user saw it, so
 *  it saved nothing and the conflict is still open. */
export async function resolveConflict(
  baseUrl: string,
  token: string,
  conflict: Pick<ConflictJson, "id" | "revision">,
  choice: "device" | "server",
): Promise<{ resolved: boolean; applied: boolean; changed?: boolean }> {
  const res = await send(
    baseUrl,
    `/api/v2/conflicts/${conflict.id}/resolve`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json", Authorization: `Bearer ${token}`,
        ...(conflict.revision ? {
          "If-Match": conflict.revision,
          "Idempotency-Key": `phone-conflict:${conflict.id}:${choice}:${conflict.revision}`,
        } : {}),
      },
      body: JSON.stringify({ choice }),
    },
  );
  if (!res.ok) {
    const e = await readError(res);
    if (e.code === "CONFLICT_CHANGED") return { resolved: false, applied: false, changed: true };
    if (e.code === "CONFLICT_ALREADY_RESOLVED" || e.code === "CONFLICT_NOT_FOUND") return { resolved: false, applied: false };
    throw new Error(`resolve failed (${res.status}) ${e.code}: ${e.message}`);
  }
  return (await res.json()) as { resolved: boolean; applied: boolean };
}

export type PushOutcome = {
  applied: number;
  conflicts: number;
  failed: number;
  failedIds: string[];
  failedEntries: RejectedEntry[];
  /** Raw applied entries for precise outbox acks. */
  appliedEntries: AppliedEntry[];
  /** Entries the server stored as conflicts; they are acked too. */
  conflictEntries: Array<{ table: string; id: string }>;
  /** Server-side id remaps (create collided with another user's id). */
  newIdMap: Array<{ table: string; from: string; to: string }>;
  truncated: boolean;
  /** Set on the last page only. Store it after the snapshot is stored. */
  cursor: string | null;
  snapshotPage: number;
  snapshot: Record<string, unknown>;
};

export async function pushChanges(
  baseUrl: string,
  token: string,
  changes: ChangeInput[],
  since: string | null,
  snapshotPage = 0,
): Promise<PushOutcome> {
  const body = {
    since: since ?? NOTHING_STORED,
    schema_version: PROTOCOL_VERSION,
    changes: changes.map((c) => ({ table: c.table, id: c.id, fields: c.fields, ...(c.base ? { base: c.base } : {}) })),
    snapshot_page: snapshotPage,
  };
  const res = await send(baseUrl, "/api/v2/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  if (res.status === 426) {
    // Schema negotiation failure (sync-transport.md rule 4): the envelope's
    // details carry required/received/supported_versions so the phone can
    // say WHICH side must be updated.
    const e = await readError(res);
    const d = (e.details ?? {}) as { required?: unknown; received?: unknown };
    throw new Error(
      `schema version mismatch — update the PC app or the phone app (${e.code}: required ${String(d.required ?? "?")}, received ${String(d.received ?? "?")})`,
    );
  }
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`sync failed (${res.status}) ${e.code}: ${e.message}`);
  }
  const json = (await res.json()) as Record<string, unknown>;
  const rawApplied = Array.isArray(json.applied) ? json.applied : [];
  const appliedEntries = rawApplied
    .map((a) => a as Record<string, unknown>)
    .filter((a) => typeof a.table === "string" && typeof a.id === "string")
    .map((a) => ({ table: a.table as string, id: a.id as string, latestRate: a.latest_rate === true, ...(a.base === undefined ? {} : { base: a.base as string | null }) }));
  const conflictEntries = (Array.isArray(json.conflicts) ? json.conflicts : [])
    .map((c) => c as Record<string, unknown>)
    .filter((c) => typeof c.table === "string" && typeof c.id === "string")
    .map((c) => ({ table: c.table as string, id: c.id as string }));
  const newIdMap = rawApplied
    .map((a) => a as Record<string, unknown>)
    .filter((a) => typeof a.id === "string" && typeof a.new_id === "string")
    .map((a) => ({ table: a.table as string, from: a.id as string, to: a.new_id as string }));
  return {
    ...summarizeSyncResult(json),
    appliedEntries,
    conflictEntries,
    newIdMap,
    truncated: json.truncated === true,
    cursor: typeof json.cursor === "string" ? json.cursor : null,
    snapshotPage: Number(json.snapshot_page ?? snapshotPage),
    snapshot: (json.snapshot ?? {}) as Record<string, unknown>,
  };
}

export type PullPageResult = {
  snapshot: Record<string, unknown>;
  cursor: string | null;
  pages: number;
  newIdMap: Array<{ table: string; from: string; to: string }>;
};

/** Pull until the server says the snapshot is complete (truncation paging). */
export async function completeSnapshotPages(
  baseUrl: string,
  token: string,
  first: PushOutcome,
  maxPages = 100,
): Promise<PullPageResult> {
  let merged: Record<string, unknown> = {};
  let newIdMap: Array<{ table: string; from: string; to: string }> = [];
  let r = first;
  for (let page = 0; page < Math.max(1, maxPages); page++) {
    for (const [t, rows] of Object.entries(r.snapshot)) {
      merged[t] = [...((merged[t] as unknown[]) ?? []), ...((rows as unknown[]) ?? [])];
    }
    newIdMap = [...newIdMap, ...r.newIdMap];
    if (!r.truncated) return { snapshot: merged, cursor: r.cursor, pages: page + 1, newIdMap };
    r = await pushChanges(baseUrl, token, [], null, page + 1);
  }
  throw new Error(`snapshot exceeds ${maxPages} pages; nothing was marked fully synced`);
}

export async function pullAll(
  baseUrl: string,
  token: string,
  since: string | null,
  maxPages = 100,
): Promise<PullPageResult> {
  const first = await pushChanges(baseUrl, token, [], since, 0);
  return completeSnapshotPages(baseUrl, token, first, maxPages);
}

export type AskProposalJson = {
  type?: string;
  category?: string | null;
  amount_eur?: number | null;
  year?: number | null;
  month?: number | null;
  requires_confirmation?: boolean;
  message?: string;
  /** Budget before the change, and its revision. Absent on older servers. */
  current_eur?: number | null;
  revision?: string;
  [key: string]: unknown;
};

export type AskOutcome = {
  answer: string | null;
  error: string | null;
  proposal: AskProposalJson | null;
  requiresLocalModel: boolean;
  toolCalls: Array<{ tool: string; result: Record<string, unknown> }>;
};

/** Deterministic ask over /api/v2/ask (r33). The error texts are for the user. */
export async function askQuestion(
  baseUrl: string,
  token: string,
  question: string,
  timeoutMs = 30_000,
): Promise<AskOutcome> {
  // The native request cannot be stopped, so a late answer is only ignored.
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(`The PC gave no answer in ${timeoutMs / 1000} seconds. Ask again, or check that the PC app is running`)), timeoutMs);
  });
  const res = await Promise.race([timeout, send(baseUrl, "/api/v2/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ question }),
  })]).finally(() => clearTimeout(timer));
  if (res.status === 401) throw new Error("The PC does not accept this phone any more. Pair it again with a new QR code");
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`The PC could not answer this question (${res.status} ${e.code}: ${e.message})`);
  }
  const j = (await res.json()) as Record<string, unknown>;
  return {
    answer: (j.answer as string | null) ?? null,
    error: (j.error as string | null) ?? null,
    proposal: (j.proposal as AskProposalJson | null) ?? null,
    requiresLocalModel: j.requires_local_model === true,
    toolCalls: ((j.tool_calls as Array<Record<string, unknown>>) ?? []).map(
      (tc) => ({
        tool: String(tc.tool ?? ""),
        result: (tc.result as Record<string, unknown>) ?? {},
      }),
    ),
  };
}

export type ApplyOutcome =
  | { kind: "applied"; revision: number | null; affectedIds: string[] }
  | { kind: "needs_confirmation"; thresholdEur: number }
  | { kind: "rejected"; detail: string }
  | { kind: "conflict"; detail: string }
  | { kind: "rate_limited"; detail: string };

/**
 * Confirm-card apply over /api/v2/ask/apply (threshold/rate-cap aware).
 * Create one idempotencyKey per confirmed proposal and send the same key on
 * a retry, so that a lost response cannot apply the change twice.
 */
export async function applyProposal(
  baseUrl: string,
  token: string,
  proposal: AskProposalJson,
  confirmed: boolean,
  idempotencyKey: string,
): Promise<ApplyOutcome> {
  const res = await send(baseUrl, "/api/v2/ask/apply", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "Idempotency-Key": idempotencyKey,
      ...(proposal.revision ? { "If-Match": proposal.revision } : {}),
    },
    body: JSON.stringify({
      type: String(proposal.type ?? ""),
      category: proposal.category ?? null,
      amount_eur: proposal.amount_eur ?? null,
      year: proposal.year ?? null,
      month: proposal.month ?? null,
      confirmed,
    }),
  });
  if (res.status === 429) {
    const e = await readError(res);
    return { kind: "rate_limited", detail: `${e.code}: ${e.message}` };
  }
  if (res.status === 409) {
    const e = await readError(res);
    return { kind: "conflict", detail: `${e.code}: ${e.message}` };
  }
  if (res.status === 400) {
    const e = await readError(res);
    return { kind: "rejected", detail: `${e.code}: ${e.message}` };
  }
  if (!res.ok) {
    const e = await readError(res);
    throw new Error(`apply failed (${res.status}) ${e.code}: ${e.message}`);
  }
  const j = (await res.json()) as Record<string, unknown>;
  if (j.requires_confirmation === true) {
    return {
      kind: "needs_confirmation",
      thresholdEur: Number(j.threshold_eur ?? 0),
    };
  }
  return {
    kind: "applied",
    revision: (j.revision as number | null) ?? null,
    affectedIds: (j.affected_ids as string[]) ?? [],
  };
}
