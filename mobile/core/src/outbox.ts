/**
 * Outbox: pending local changes awaiting a successful /api/v2/sync push.
 *
 * One entry per (table,id), last write wins per field: edits carry only the
 * changed fields, so re-enqueueing a record merges into its queued fields and
 * an offline create keeps the fields a later edit does not mention. The server
 * decides create-vs-update and detects conflicts. Durability arrives with op-sqlite persistence.
 */
import type { ChangeInput } from "./sync.ts";

export type DrainedChange = ChangeInput & { generation: number };
type AppliedEntry = { table?: unknown; id?: unknown; base?: string | null };
type IdRemap = { table: string; from: string; to: string };

export class Outbox {
  private entries: DrainedChange[] = [];
  private nextGeneration = 0;

  /** `base` is the stored sync cursor. The server compares an edit with the
   *  version at that cursor, so an entry keeps the base of its first edit. */
  push(table: string, id: string, fields: Record<string, unknown>, base?: string | null): void {
    if (!table || !id) throw new Error("outbox push needs table and id");
    const i = this.entries.findIndex((e) => e.table === table && e.id === id);
    const entryBase = i >= 0 ? this.entries[i].base : base;
    const next = {
      table, id, fields: { ...this.entries[i]?.fields, ...fields }, generation: ++this.nextGeneration,
      ...(entryBase ? { base: entryBase } : {}),
    };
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
   *  resolved would overwrite the newer server version. An entry edited during
   *  the sync stays queued. If the server applied its first part, its base
   *  becomes the `base` that the server gave, or the new `cursor` from an older server. It keeps
   *  its base if the server gave null (the row had changed before, with the same values), and
   *  after a conflict, so that the rest conflicts too. */
  ack(applied: AppliedEntry[], drained: DrainedChange[] = [], remaps: IdRemap[] = [], cursor?: string | null, conflicts: AppliedEntry[] = []): void {
    const keys = (entries: AppliedEntry[]) => new Set(
      entries
        .filter((a) => a && typeof a.table === "string" && typeof a.id === "string")
        .map((a) => `${(a.table as string)}:${(a.id as string)}`),
    );
    const accepted = keys(applied);
    const bases = new Map(applied.map((a) => [`${String(a?.table)}:${String(a?.id)}`, a?.base]));
    const conflicted = keys(conflicts);
    const drainedGeneration = new Map(drained.map((e) => [`${e.table}:${e.id}`, e.generation]));
    const remap = new Map(remaps.map((m) => [`${m.table}:${m.from}`, m.to]));
    this.entries = this.entries.flatMap((e) => {
      const key = `${e.table}:${e.id}`;
      if (!accepted.has(key) && !conflicted.has(key)) return [e];
      const generation = drainedGeneration.get(key);
      if (generation === undefined || generation === e.generation) return [];
      const nextId = remap.get(key);
      const given = bases.get(key);
      const base = conflicted.has(key) ? null : given === undefined ? cursor : given;
      return [{ ...e, ...(nextId ? { id: nextId } : {}), ...(base ? { base } : {}) }];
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
    return this.entries.map((e) => ({
      table: e.table, id: e.id, fields: { ...e.fields }, ...(e.base ? { base: e.base } : {}),
    }));
  }

  static fromJSON(raw: unknown): Outbox {
    const ob = new Outbox();
    if (Array.isArray(raw)) {
      for (const e of raw) {
        const rec = (e ?? {}) as Record<string, unknown>;
        if (typeof rec.table === "string" && typeof rec.id === "string"
            && rec.fields && typeof rec.fields === "object") {
          ob.push(rec.table, rec.id, rec.fields as Record<string, unknown>,
            typeof rec.base === "string" ? rec.base : null);
        }
      }
    }
    return ob;
  }
}
