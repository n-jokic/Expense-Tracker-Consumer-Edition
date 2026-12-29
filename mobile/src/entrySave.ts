import { Outbox } from "../core/src/outbox.ts";
import { makeSyncStateStore } from "./persist.ts";
import { SQLiteKV, SQLiteStore, type TransactionalDatabase } from "./sqliteStore.ts";

/** Stores a new entry and its queued change for the PC together, or neither.
 *  The outbox in memory gets the change only after the commit, so a sync never
 *  sends an entry that is not on the phone. */
export function saveNewEntry(
  db: TransactionalDatabase, outbox: Outbox, cursor: string | null,
  table: string, id: string, fields: Record<string, unknown>, write: (store: SQLiteStore) => Promise<void>,
): Promise<void> {
  return db.transaction(async (tx) => {
    await write(new SQLiteStore(tx));
    const next = Outbox.fromJSON(outbox.toJSON());
    next.push(table, id, fields, cursor);
    await makeSyncStateStore(new SQLiteKV(tx)).saveOutbox(next);
  }, () => outbox.push(table, id, fields, cursor));
}

/** Reads the outbox when it is this write's turn, so that it includes an entry
 *  whose save was still running when this function was called. */
export function saveOutbox(db: TransactionalDatabase, outbox: Outbox): Promise<void> {
  return db.transaction((tx) => makeSyncStateStore(new SQLiteKV(tx)).saveOutbox(outbox));
}
