/**
 * Outbox: pending local changes awaiting a successful /api/v2/sync push.
 *
 * Last-write-wins per (table,id): re-enqueueing a record replaces its
 * queued fields so the outbox never grows with duplicate work. The server
 * decides create-vs-update and detects conflicts; the client only needs
 * the final field set. Durability arrives with op-sqlite persistence.
 */
import type { ChangeInput } from "./sync.ts";

export type DrainedChange = ChangeInput & { generation: number };
type AppliedEntry = { table?: unknown; id?: unknown };
type IdRemap = { table: string; from: string; to: string };

export class Outbox {
  private entries: DrainedChange[] = [];
  private nextGeneration = 0;

  push(table: string, id: string, fields: Record<string, unknown>): void {
    if (!table || !id) throw new Error("outbox push needs table and id");
    const i = this.entries.findIndex((e) => e.table === table && e.id === id);
    const next = { table, id, fields, generation: ++this.nextGeneration };
    if (i >= 0) this.entries[i] = next;
    else this.entries.push(next);
  }

  get size(): number {
    return this.entries.length;
}

  drain(max = 500): DrainedChange[] {
    return this.entries.slice(0, Math.max(1, max)).map((e) => ({
      ...e, fields: { ...e.fields },
    }));
  }

  /** Remove entries that the server applied or recorded as a conflict; failed
   *  entries stay queued. Re-sending a conflicted edit after the conflict is
   *  resolved would overwrite the newer server version. */
  ack(applied: AppliedEntry[], drained: DrainedChange[] = [], remaps: IdRemap[] = []): void {
    const done = new Set(
      applied
        .filter((a) => a && typeof a.table === "string" && typeof a.id === "string")
        .map((a) => `${(a.table as string)}:${(a.id as string)}`),
    );
    const drainedGeneration = new Map(drained.map((e) => [`${e.table}:${e.id}`, e.generation]));
    const remap = new Map(remaps.map((m) => [`${m.table}:${m.from}`, m.to]));
    this.entries = this.entries.flatMap((e) => {
      const key = `${e.table}:${e.id}`;
      if (!done.has(key)) return [e];
      const generation = drainedGeneration.get(key);
      if (generation === undefined || generation === e.generation) return [];
      const nextId = remap.get(key);
      return [nextId ? { ...e, id: nextId } : e];
    });
  }

  /** Changes newer than a completed drain, for snapshot protection. */
  pendingAfter(drained: DrainedChange[], remaps: IdRemap[] = []): ChangeInput[] {
    const drainedGeneration = new Map(drained.map((e) => [`${e.table}:${e.id}`, e.generation]));
    const remap = new Map(remaps.map((m) => [`${m.table}:${m.from}`, m.to]));
    return this.entries
      .filter((e) => e.generation > (drainedGeneration.get(`${e.table}:${e.id}`) ?? -1))
      .map((e) => {
        const nextId = remap.get(`${e.table}:${e.id}`);
        return nextId ? { ...e, id: nextId } : { table: e.table, id: e.id, fields: { ...e.fields } };
      });
  }

  /** Durability seam: serialize for storage, restore on app start. */
  toJSON(): ChangeInput[] {
    return this.entries.map((e) => ({ table: e.table, id: e.id, fields: { ...e.fields } }));
  }

  static fromJSON(raw: unknown): Outbox {
    const ob = new Outbox();
    if (Array.isArray(raw)) {
      for (const e of raw) {
        const rec = (e ?? {}) as Record<string, unknown>;
        if (typeof rec.table === "string" && typeof rec.id === "string"
            && rec.fields && typeof rec.fields === "object") {
          ob.push(rec.table, rec.id, rec.fields as Record<string, unknown>);
        }
      }
    }
    return ob;
  }
}
