/**
 * Outbox: pending local changes awaiting a successful /api/v2/sync push.
 *
 * Last-write-wins per (table,id): re-enqueueing a record replaces its
 * queued fields so the outbox never grows with duplicate work. The server
 * decides create-vs-update and detects conflicts; the client only needs
 * the final field set. Durability arrives with op-sqlite persistence.
 */
import type { ChangeInput } from "./sync.ts";

export class Outbox {
  private entries: ChangeInput[] = [];

  push(table: string, id: string, fields: Record<string, unknown>): void {
    if (!table || !id) throw new Error("outbox push needs table and id");
    const i = this.entries.findIndex((e) => e.table === table && e.id === id);
    if (i >= 0) this.entries[i] = { table, id, fields };
    else this.entries.push({ table, id, fields });
  }

  get size(): number {
    return this.entries.length;
}

  drain(max = 500): ChangeInput[] {
    return this.entries.slice(0, Math.max(1, max));
  }

  /** Remove successfully-applied entries; failed/conflicted stay queued. */
  ack(applied: Array<{ table?: unknown; id?: unknown }>): void {
    const done = new Set(
      applied
        .filter((a) => a && typeof a.table === "string" && typeof a.id === "string")
        .map((a) => `${(a.table as string)}:${(a.id as string)}`),
    );
    this.entries = this.entries.filter(
      (e) => !done.has(`${e.table}:${e.id}`),
    );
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
