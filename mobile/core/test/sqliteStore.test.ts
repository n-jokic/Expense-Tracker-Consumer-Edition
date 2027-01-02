import assert from "node:assert/strict";
import { initializeEncryptedDatabase, type SQLiteDatabase } from "../../src/sqliteStore.ts";

const executed: string[] = [];
const db: SQLiteDatabase = {
  execAsync: async (sql) => { executed.push(sql); },
  runAsync: async () => undefined,
  getFirstAsync: async <T>(sql: string) => sql.includes("cipher_version") ? ({ cipher_version: "4.5.0" } as T) : null,
  getAllAsync: async () => [],
};

await assert.rejects(() => initializeEncryptedDatabase(db, "A".repeat(64)), /lowercase hex/);
await initializeEncryptedDatabase(db, "a".repeat(64));
assert.match(executed[0], /^PRAGMA key/);
assert.match(executed[1], /CREATE TABLE IF NOT EXISTS expenses/);
assert.match(executed[2], /PRAGMA user_version = 10/);
console.log("sqliteStore checks passed");
