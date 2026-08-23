const MAX_FIELDS = 20;
const MAX_KEY_LENGTH = 48;
const MAX_VALUE_LENGTH = 160;
const MAX_DEPTH = 2;
const MAX_NESTED_KEYS = 8;

export type ConflictField = {
  key: string;
  device: string;
  server: string;
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function truncate(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

function keysOf(value: Record<string, unknown>): string[] {
  try {
    return Object.keys(value).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  } catch {
    return [];
  }
}

function read(value: Record<string, unknown>, key: string): unknown {
  try {
    return value[key];
  } catch {
    return "[unavailable]";
  }
}

function formatValue(value: unknown, depth = 0, seen = new WeakSet<object>()): string {
  if (depth > MAX_DEPTH) return "[depth limited]";
  if (value === null) return "null";
  if (typeof value === "string") return truncate(value, MAX_VALUE_LENGTH);
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") {
    return String(value);
  }
  if (typeof value === "undefined") return "undefined";
  if (typeof value === "function" || typeof value === "symbol") return `[${typeof value}]`;
  if (seen.has(value)) return "[circular]";
  seen.add(value);

  const record = value as Record<string, unknown>;
  const keys = keysOf(record);
  const parts = keys
    .slice(0, MAX_NESTED_KEYS)
    .map((key) => `${truncate(key, MAX_KEY_LENGTH)}: ${formatValue(read(record, key), depth + 1, seen)}`);
  if (keys.length > MAX_NESTED_KEYS) parts.push("…");
  seen.delete(value);
  return truncate(`{${parts.join(", ")}}`, MAX_VALUE_LENGTH);
}

function has(value: Record<string, unknown>, key: string): boolean {
  try {
    return Object.prototype.hasOwnProperty.call(value, key);
  } catch {
    return false;
  }
}

export function formatConflictFields(deviceValue: unknown, serverValue: unknown): ConflictField[] {
  const device = isRecord(deviceValue) ? deviceValue : {};
  const server = isRecord(serverValue) ? serverValue : {};
  const keys = [...new Set([...keysOf(device), ...keysOf(server)])]
    .sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))
    .slice(0, MAX_FIELDS);

  return keys.map((key) => ({
    key: truncate(key, MAX_KEY_LENGTH),
    device: has(device, key) ? formatValue(read(device, key)) : "Not present",
    server: has(server, key) ? formatValue(read(server, key)) : "Not present",
  }));
}
