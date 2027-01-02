/**
 * Persistence seam for sync state (token, paired URL, outbox).
 *
 * Production injects SQLite for durable non-secret values and SecureStore for
 * the pairing token. MemoryKV remains the dependency-free test double.
 */
import { Outbox } from "../core/src/outbox.ts";
import { parseBootstrap, type BootstrapJson } from "../core/src/sync.ts";
import type { EntryDraft } from "./entryDraft.ts";
import type { ConflictJson } from "./syncClient.ts";

export type KV = {
  get(key: string): Promise<string | null>;
  set(key: string, value: string): Promise<void>;
};

export class MemoryKV implements KV {
  private map = new Map<string, string>();
  get(key: string): Promise<string | null> {
    return Promise.resolve(this.map.get(key) ?? null);
  }
  set(key: string, value: string): Promise<void> {
    this.map.set(key, value);
    return Promise.resolve();
  }
}

export type RateCacheState = {
  rates: Record<string, number>;
  fetchedAt: string | null;
};

export function makeRateCacheStore(kv: KV) {
  const KEY = "rateCache.v1";
  return {
    async load(): Promise<RateCacheState> {
      try {
        const raw = await kv.get(KEY);
        if (!raw) return { rates: {}, fetchedAt: null };
        const j = JSON.parse(raw) as RateCacheState;
        return {
          rates: (j.rates as Record<string, number>) ?? {},
          fetchedAt: j.fetchedAt ?? null,
        };
      } catch {
        return { rates: {}, fetchedAt: null }; // corrupted: defaults
      }
    },
    async save(state: RateCacheState): Promise<void> {
      await kv.set(KEY, JSON.stringify(state));
    },
    async clear(): Promise<void> {
      await kv.set(KEY, "");
    },
  };
}

/** An expense that could not be saved because its exchange rate is unknown. It must
 *  outlive a restart and a lock, because the user first has to sync. */
export function makeDraftStore(kv: KV) {
  const KEY = "draft.expense.v1";
  return {
    async load(): Promise<EntryDraft | null> {
      try {
        return JSON.parse(await kv.get(KEY) || "null") as EntryDraft | null;
      } catch {
        return null;
      }
    },
    async save(draft: EntryDraft | null): Promise<void> {
      await kv.set(KEY, draft ? JSON.stringify(draft) : "");
    },
  };
}

export type SyncState = {
  token: string | null;
  url: string | null;
  outbox: Outbox;
  /** Last server cursor whose snapshot is fully stored on this phone. */
  cursor: string | null;
  lastSuccessAt: string | null;
};

export const SYNC_TOKEN_KEY = "sync.v3.token";
export const BOOTSTRAP_KEY = "sync.v3.bootstrap";
/** "1" after a new pairing, and after an app update that can store rows which the PC sent before. */
export const COMPLETE_SYNC_KEY = "sync.v3.complete";

export function makeBootstrapStore(kv: KV) {
  return {
    async load(): Promise<BootstrapJson | null> {
      try {
        const raw = await kv.get(BOOTSTRAP_KEY);
        return raw ? parseBootstrap(JSON.parse(raw)) : null;
      } catch {
        return null;
      }
    },
    async save(bootstrap: BootstrapJson): Promise<void> {
      await kv.set(BOOTSTRAP_KEY, JSON.stringify(parseBootstrap(bootstrap)));
    },
    async clear(): Promise<void> {
      await kv.set(BOOTSTRAP_KEY, "");
    },
  };
}

export function makeSyncStateStore(kv: KV) {
  const K = (n: string) => `sync.v3.${n}`;
  return {
    async load(): Promise<SyncState> {
      const [token, url, outboxJson, lastSuccessAt, cursor] = await Promise.all([
        kv.get(SYNC_TOKEN_KEY), kv.get(K("url")), kv.get(K("outbox")),
        kv.get(K("last_success_at")), kv.get(K("cursor")),
      ]);
      let outbox = new Outbox();
      try {
        outbox = Outbox.fromJSON(outboxJson ? JSON.parse(outboxJson) : []);
      } catch {
        outbox = new Outbox(); // corrupted payload: start clean, never crash
      }
      return { token: token || null, url: url || null, outbox, cursor: cursor || null,
               lastSuccessAt: lastSuccessAt || null };
    },
    /** The open conflicts of the last sync. The phone has to show them after a restart
     *  or a lock, also when it cannot reach the PC. */
    async loadConflicts(): Promise<ConflictJson[]> {
      try {
        return JSON.parse(await kv.get(K("conflicts")) || "[]") as ConflictJson[];
      } catch {
        return []; // the next sync gets them again
      }
    },
    async saveConflicts(conflicts: ConflictJson[]): Promise<void> {
      await kv.set(K("conflicts"), JSON.stringify(conflicts));
    },
    /** The first sync of a new pairing is complete. The cursor stays: it is the `base` of
     *  edits of the entries that the phone already has. The ids of the conflicts belong to
     *  the PC of the old pairing. */
    async saveToken(url: string, token: string): Promise<void> {
      await kv.set(COMPLETE_SYNC_KEY, "1");
      await kv.set(K("conflicts"), "");
      await kv.set(K("url"), url);
      await kv.set(SYNC_TOKEN_KEY, token);
    },
    async saveOutbox(ob: Outbox): Promise<void> {
      await kv.set(K("outbox"), JSON.stringify(ob.toJSON()));
    },
    async needsCompleteSync(): Promise<boolean> {
      return await kv.get(COMPLETE_SYNC_KEY) === "1";
    },
    /** The snapshot of this cursor is stored. A sync that had to be complete was complete. */
    async saveCursor(cursor: string): Promise<void> {
      await kv.set(K("cursor"), cursor);
      await kv.set(COMPLETE_SYNC_KEY, "");
    },
    async saveLastSuccess(at: string): Promise<void> {
      await kv.set(K("last_success_at"), at);
    },
    async clear(): Promise<void> {
      await kv.set(SYNC_TOKEN_KEY, "");
      await kv.set(K("url"), "");
      await kv.set(K("outbox"), "[]");
      await kv.set(K("cursor"), "");
      await kv.set(K("conflicts"), "");
      await kv.set(K("last_success_at"), "");
    },
  };
}
