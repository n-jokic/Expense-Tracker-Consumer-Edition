import * as Crypto from "expo-crypto";
import * as SecureStore from "expo-secure-store";
import { openDatabaseAsync } from "expo-sqlite";

import { type KV, SYNC_TOKEN_KEY } from "./persist";
import {
  initializeEncryptedDatabase,
  serializeDatabase,
  SQLiteKV,
  SQLiteStore,
  type TransactionalDatabase,
} from "./sqliteStore";

const DATABASE_KEY = "expense_tracker.database_key.v1";
const DATABASE_KEY_OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED,
};
const DEVICE_TOKEN_OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};

function toHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function databaseKey(): Promise<string> {
  const existing = await SecureStore.getItemAsync(DATABASE_KEY, DATABASE_KEY_OPTIONS);
  if (existing) return existing;
  const created = toHex(await Crypto.getRandomBytesAsync(32));
  await SecureStore.setItemAsync(DATABASE_KEY, created, DATABASE_KEY_OPTIONS);
  return created;
}

class DeviceKV implements KV {
  constructor(private readonly durable: KV) {}

  get(key: string): Promise<string | null> {
    if (key === SYNC_TOKEN_KEY) {
      return SecureStore.getItemAsync(key, DEVICE_TOKEN_OPTIONS);
    }
    return this.durable.get(key);
  }

  async set(key: string, value: string): Promise<void> {
    if (key !== SYNC_TOKEN_KEY) {
      await this.durable.set(key, value);
    } else if (value) {
      await SecureStore.setItemAsync(key, value, DEVICE_TOKEN_OPTIONS);
    } else {
      await SecureStore.deleteItemAsync(key, DEVICE_TOKEN_OPTIONS);
    }
  }
}

export async function openDevicePersistence(): Promise<{
  store: SQLiteStore;
  kv: KV;
  db: TransactionalDatabase;
}> {
  const key = await databaseKey();
  const db = serializeDatabase(await openDatabaseAsync("expense-tracker.db"));
  await initializeEncryptedDatabase(db, key);
  const sqliteKV = new SQLiteKV(db);
  return { store: new SQLiteStore(db), kv: new DeviceKV(sqliteKV), db };
}
