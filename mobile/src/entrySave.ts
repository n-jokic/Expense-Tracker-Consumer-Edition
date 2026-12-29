import { Outbox } from "../core/src/outbox.ts";
import { makeSyncStateStore } from "./persist.ts";
import { SQLiteKV, SQLiteStore, type SQLiteDatabase, type TransactionalDatabase } from "./sqliteStore.ts";

/** Stores a new entry and its queued change for the PC together, or neither.
 *  The outbox in memory gets the change only after the commit, so a sync never
 *  sends an entry that is not on the phone. */
export function saveNewEntry(
  db: TransactionalDatabase, outbox: Outbox, cursor: string | null,
  table: string, id: string, fields: Record<string, unknown>, write: (store: SQLiteStore, tx: SQLiteDatabase) => Promise<void>,
): Promise<void> {
  return db.transaction(async (tx) => {
    await write(new SQLiteStore(tx), tx);
    const next = Outbox.fromJSON(outbox.toJSON());
    next.push(table, id, fields, cursor);
    await makeSyncStateStore(new SQLiteKV(tx)).saveOutbox(next);
  }, () => outbox.push(table, id, fields, cursor));
}

/** The same for an edit or a deletion of a stored entry. A sync can give the entry
 *  another id while this waits for its turn. Then an edit would store it twice. */
export function saveChange(
  db: TransactionalDatabase, outbox: Outbox, cursor: string | null,
  table: string, id: string, fields: Record<string, unknown>, write: (store: SQLiteStore) => Promise<void>,
): Promise<void> {
  return saveNewEntry(db, outbox, cursor, table, id, fields, async (store, tx) => {
    if (!await tx.getFirstAsync(`SELECT 1 FROM ${table} WHERE id=?`, id)) {
      throw new Error("A sync changed or removed this entry. Close it and open it again.");
    }
    await write(store);
  });
}

/** Reads the outbox when it is this write's turn, so that it includes an entry
 *  whose save was still running when this function was called. */
export function saveOutbox(db: TransactionalDatabase, outbox: Outbox): Promise<void> {
  return db.transaction((tx) => makeSyncStateStore(new SQLiteKV(tx)).saveOutbox(outbox));
}
