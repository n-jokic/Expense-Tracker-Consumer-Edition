/**
 * Persistence seam for sync state (token, paired URL, outbox).
 *
 * The app ships with MemoryKV (session-only). A durable backend
 * (op-sqlite / expo-file-system) implements the same two-method KV and is
 * injected at the call site — no other code changes. Keys are namespaced
 * so a future multi-account store can add a prefix.
 */
import { Outbox } from "../core/src/outbox";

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

export type SyncState = { token: string | null; url: string | null; outbox: Outbox };

export function makeSyncStateStore(kv: KV) {
  const K = (n: string) => `sync.v3.${n}`;
  return {
    async load(): Promise<SyncState> {
      const [token, url, outboxJson] = await Promise.all([
        kv.get(K("token")), kv.get(K("url")), kv.get(K("outbox")),
      ]);
      let outbox = new Outbox();
      try {
        outbox = Outbox.fromJSON(outboxJson ? JSON.parse(outboxJson) : []);
      } catch {
        outbox = new Outbox(); // corrupted payload: start clean, never crash
      }
      return { token, url, outbox };
    },
    async saveToken(url: string, token: string): Promise<void> {
      await kv.set(K("url"), url);
      await kv.set(K("token"), token);
    },
    async saveOutbox(ob: Outbox): Promise<void> {
      await kv.set(K("outbox"), JSON.stringify(ob.toJSON()));
    },
    async clear(): Promise<void> {
      await kv.set(K("token"), "");
      await kv.set(K("url"), "");
      await kv.set(K("outbox"), "[]");
    },
  };
}
