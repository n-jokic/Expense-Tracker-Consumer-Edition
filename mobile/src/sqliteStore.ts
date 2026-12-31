import type { Account, Expense, Holding, Income, LocalStore, Loan, RecurringBill, SavingsEntry, TermAccount } from "./store";
import { COMPLETE_SYNC_KEY, type KV } from "./persist.ts";
import type { Trip } from "../core/src/merge.ts";

type Value = string | number | null;
export type SQLiteDatabase = {
  execAsync(sql: string): Promise<unknown>;
  runAsync(sql: string, ...params: Value[]): Promise<unknown>;
  getFirstAsync<T>(sql: string, ...params: Value[]): Promise<T | null>;
  getAllAsync<T>(sql: string, ...params: Value[]): Promise<T[]>;
};

export type TransactionalDatabase = SQLiteDatabase & {
  /** `committed` runs before the next database call starts. */
  transaction(work: (tx: SQLiteDatabase) => Promise<void>, committed?: () => void): Promise<void>;
};

/** Runs one database call at a time. The app has one connection, so without this
 *  a sync write could land in an open transaction and be rolled back with it. */
export function serializeDatabase(db: SQLiteDatabase): TransactionalDatabase {
  let last: Promise<unknown> = Promise.resolve();
  const run = <T>(task: () => Promise<T>): Promise<T> => {
    const result = last.then(task);
    last = result.catch(() => undefined);
    return result;
  };
  return {
    execAsync: (sql) => run(() => db.execAsync(sql)),
    runAsync: (sql, ...params) => run(() => db.runAsync(sql, ...params)),
    getFirstAsync: <T>(sql: string, ...params: Value[]) => run(() => db.getFirstAsync<T>(sql, ...params)),
    getAllAsync: <T>(sql: string, ...params: Value[]) => run(() => db.getAllAsync<T>(sql, ...params)),
    transaction: (work, committed) => run(async () => {
      await db.execAsync("BEGIN");
      try {
        await work(db);
        await db.execAsync("COMMIT");
      } catch (error) {
        // SQLite may have rolled back already, for example on a full disk.
        await db.execAsync("ROLLBACK").catch(() => undefined);
        throw error;
      }
      committed?.();
    }),
  };
}

const TABLES = ["expenses", "income", "savings", "savings_accounts", "loans", "holdings"] as const;
type Table = typeof TABLES[number];
/** Bump additively only: fresh installs create this shape directly; existing
 *  stores replay each step from their user_version (see initializeEncryptedDatabase). */
const SCHEMA_VERSION = 10;
// expenses.note holds the description. Its name is from before the notes existed.
// trips.data is the whole trip as JSON: the phone only reads trips, and always all of them.
const schema = `
CREATE TABLE IF NOT EXISTS account (singleton INTEGER PRIMARY KEY CHECK(singleton = 1), id TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS expenses (id TEXT PRIMARY KEY, amount_eur REAL NOT NULL, currency TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, trip_id TEXT, subcategory TEXT, notes TEXT, amount REAL, rec_template_id TEXT, recurring INTEGER);
CREATE TABLE IF NOT EXISTS income (id TEXT PRIMARY KEY, source TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL, managed_by TEXT);
CREATE TABLE IF NOT EXISTS savings (id TEXT PRIMARY KEY, goal_name TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL, term_transfer INTEGER, managed_by TEXT);
CREATE TABLE IF NOT EXISTS savings_accounts (id TEXT PRIMARY KEY, goal_name TEXT NOT NULL, amount_eur REAL NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS loans (id TEXT PRIMARY KEY, name TEXT NOT NULL, principal_eur REAL NOT NULL, status TEXT);
CREATE TABLE IF NOT EXISTS holdings (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cost_eur REAL NOT NULL, quantity REAL);
CREATE TABLE IF NOT EXISTS recurring (id TEXT PRIMARY KEY, description TEXT NOT NULL, category TEXT NOT NULL, amount REAL, currency TEXT NOT NULL, amount_eur REAL NOT NULL, due_day INTEGER, start_month TEXT, active INTEGER NOT NULL, notes TEXT);
CREATE TABLE IF NOT EXISTS trips (id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);`;

const SETTLE_DETAILS = "UPDATE expenses SET subcategory = COALESCE(subcategory, ''), notes = COALESCE(notes, ''), rec_template_id = COALESCE(rec_template_id, '')";

export async function initializeEncryptedDatabase(db: SQLiteDatabase, keyHex: string): Promise<void> {
  if (!/^[0-9a-f]{64}$/.test(keyHex)) throw new Error("SQLCipher key must be exactly 64 lowercase hex characters");
  await db.execAsync(`PRAGMA key = "x'${keyHex}'";`);
  const cipher = await db.getFirstAsync<{ cipher_version?: string }>("PRAGMA cipher_version;");
  if (!cipher?.cipher_version) throw new Error("SQLCipher is unavailable");
  const from = (await db.getFirstAsync<{ user_version?: number }>("PRAGMA user_version;"))?.user_version ?? 0;
  await db.execAsync(`PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON; ${schema}`);
  // v1 stores already have every table; migration v2 adds the trip link,
  // v3 the mark of a move between a goal and its term deposit, v4 the
  // subcategory and the notes of an expense, v5 its original amount, v6 the
  // status of a loan and the units of a holding, v7 the recurring bills (a new
  // table) and the link of an expense to its bill, v8 the trips (a new table),
  // v9 the part of the PC app that owns an income or savings entry, v10 the
  // notes of a recurring bill.
  // Column-migrate BEFORE stamping so an interrupted run replays safely.
  if (from >= 1 && from < SCHEMA_VERSION) {
    const cols = await db.getAllAsync<{ name: string }>("PRAGMA table_info(expenses);");
    if (!cols.some((c) => c.name === "trip_id")) {
      await db.execAsync("ALTER TABLE expenses ADD COLUMN trip_id TEXT;");
    }
    const savingsCols = await db.getAllAsync<{ name: string }>("PRAGMA table_info(savings);");
    if (!savingsCols.some((c) => c.name === "term_transfer")) {
      await db.execAsync("ALTER TABLE savings ADD COLUMN term_transfer INTEGER;");
    }
    for (const name of ["subcategory", "notes"]) {
      if (!cols.some((c) => c.name === name)) await db.execAsync(`ALTER TABLE expenses ADD COLUMN ${name} TEXT;`);
    }
    if (!cols.some((c) => c.name === "amount")) await db.execAsync("ALTER TABLE expenses ADD COLUMN amount REAL;");
    for (const [name, type] of [["rec_template_id", "TEXT"], ["recurring", "INTEGER"]] as const) {
      if (!cols.some((c) => c.name === name)) await db.execAsync(`ALTER TABLE expenses ADD COLUMN ${name} ${type};`);
    }
    // Every sync sends all loans, holdings and bills, so the next one fills their columns.
    for (const [table, name, type] of [["loans", "status", "TEXT"], ["holdings", "quantity", "REAL"], ["income", "managed_by", "TEXT"], ["savings", "managed_by", "TEXT"], ["recurring", "notes", "TEXT"]] as const) {
      const present = await db.getAllAsync<{ name: string }>(`PRAGMA table_info(${table});`);
      if (!present.some((c) => c.name === name)) await db.execAsync(`ALTER TABLE ${table} ADD COLUMN ${name} ${type};`);
    }
    // The PC can have values for the old rows, so they stay NULL (unknown) until
    // the next sync. A phone that was never paired has only its own rows.
    const paired = await db.getFirstAsync("SELECT 1 FROM kv WHERE key = 'sync.v3.url' AND value <> ''");
    if (!paired) await db.execAsync(`${SETTLE_DETAILS};`);
    // The PC sent its trips and the owners of its entries before this phone could store them, and
    // sends a row again only when it changes. So the next sync asks for everything, once (persist.ts).
    else if (from < 9) await db.runAsync("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", COMPLETE_SYNC_KEY, "1");
  }
  if (from < SCHEMA_VERSION) await db.execAsync(`PRAGMA user_version = ${SCHEMA_VERSION};`);
}

type Row = Record<string, unknown>;
const map = <T>(table: string, r: Row): T => {
  if (table === "expenses") return { id: r.id, amount: r.amount ?? (r.currency === "EUR" ? r.amount_eur : null), amountEur: r.amount_eur, currency: r.currency, category: r.category, subcategory: r.subcategory ?? null, description: r.note, notes: r.notes ?? null, createdAt: r.created_at, tripId: r.trip_id ?? null, recTemplateId: r.rec_template_id ?? null, recurring: r.recurring === 1 } as T;
  if (table === "income") return { id: r.id, source: r.source, amountEur: r.amount_eur, createdAt: r.created_at, managedBy: r.managed_by ?? null } as T;
  if (table === "savings") return { id: r.id, goalName: r.goal_name, amountEur: r.amount_eur, createdAt: r.created_at, termTransfer: r.term_transfer === 1, managedBy: r.managed_by ?? null } as T;
  if (table === "savings_accounts") return { id: r.id, goalName: r.goal_name, amountEur: r.amount_eur, status: r.status } as T;
  if (table === "loans") return { id: r.id, name: r.name, principalEur: r.principal_eur, status: r.status ?? null } as T;
  if (table === "holdings") return { id: r.id, symbol: r.symbol, costEur: r.cost_eur, quantity: r.quantity ?? null } as T;
  if (table === "recurring") return { id: r.id, description: r.description, category: r.category, amount: r.amount, currency: r.currency, amount_eur: r.amount_eur, due_day: r.due_day, start_month: r.start_month, active: r.active === 1, notes: r.notes ?? null } as T;
  if (table === "trips") return JSON.parse(r.data as string) as T;
  return r as T;
};

export class SQLiteStore implements LocalStore {
  private readonly db: SQLiteDatabase;
  constructor(db: SQLiteDatabase) { this.db = db; }
  async getAccount() { const r = await this.db.getFirstAsync<Account>("SELECT id,name FROM account WHERE singleton=1"); return r ? { id: r.id, name: r.name } : null; }
  async putAccount(a: Account) { await this.db.runAsync("INSERT INTO account(singleton,id,name) VALUES(1,?,?) ON CONFLICT(singleton) DO UPDATE SET id=excluded.id,name=excluded.name", a.id, a.name); }

  private async list<T>(table: string): Promise<T[]> { return (await this.db.getAllAsync<Row>(`SELECT * FROM ${table} ORDER BY rowid`)).map((r) => map<T>(table, r)); }
  private async put(table: string, columns: string[], values: Value[]) {
    const qs = columns.map(() => "?").join(",");
    const updates = columns.slice(1).map((c) => `${c}=excluded.${c}`).join(",");
    await this.db.runAsync(`INSERT INTO ${table}(${columns.join(",")}) VALUES(${qs}) ON CONFLICT(id) DO UPDATE SET ${updates}`, ...values);
  }
  private async remove(table: string, id: string) { await this.db.runAsync(`DELETE FROM ${table} WHERE id=?`, id); }

  listExpenses() { return this.list<Expense>("expenses"); }
  addExpense(e: Expense) { return this.put("expenses", ["id", "amount_eur", "currency", "category", "note", "created_at", "trip_id", "subcategory", "notes", "amount", "rec_template_id", "recurring"], [e.id, e.amountEur, e.currency, e.category, e.description, e.createdAt, e.tripId ?? null, e.subcategory ?? null, e.notes ?? null, e.amount ?? null, e.recTemplateId ?? null, e.recurring ? 1 : 0]); }
  updateExpense(e: Expense) { return this.addExpense(e); }
  async settleExpenseDetails() { await this.db.runAsync(SETTLE_DETAILS); }
  deleteExpense(id: string) { return this.remove("expenses", id); }
  listIncomes() { return this.list<Income>("income"); }
  addIncome(i: Income) { return this.put("income", ["id", "source", "amount_eur", "created_at", "managed_by"], [i.id, i.source, i.amountEur, i.createdAt, i.managedBy ?? null]); }
  updateIncome(i: Income) { return this.addIncome(i); }
  deleteIncome(id: string) { return this.remove("income", id); }
  listSavings() { return this.list<SavingsEntry>("savings"); }
  addSavings(s: SavingsEntry) { return this.put("savings", ["id", "goal_name", "amount_eur", "created_at", "term_transfer", "managed_by"], [s.id, s.goalName, s.amountEur, s.createdAt, s.termTransfer ? 1 : 0, s.managedBy ?? null]); }
  updateSavings(s: SavingsEntry) { return this.addSavings(s); }
  deleteSavings(id: string) { return this.remove("savings", id); }
  listAccounts() { return this.list<TermAccount>("savings_accounts"); }
  addAccount(a: TermAccount) { return this.put("savings_accounts", ["id", "goal_name", "amount_eur", "status"], [a.id, a.goalName, a.amountEur, a.status]); }
  updateAccount(a: TermAccount) { return this.addAccount(a); }
  deleteAccount(id: string) { return this.remove("savings_accounts", id); }
  listLoans() { return this.list<Loan>("loans"); }
  addLoan(l: Loan) { return this.put("loans", ["id", "name", "principal_eur", "status"], [l.id, l.name, l.principalEur, l.status ?? null]); }
  updateLoan(l: Loan) { return this.addLoan(l); }
  deleteLoan(id: string) { return this.remove("loans", id); }
  listHoldings() { return this.list<Holding>("holdings"); }
  addHolding(h: Holding) { return this.put("holdings", ["id", "symbol", "cost_eur", "quantity"], [h.id, h.symbol, h.costEur, h.quantity ?? null]); }
  updateHolding(h: Holding) { return this.addHolding(h); }
  deleteHolding(id: string) { return this.remove("holdings", id); }
  listRecurring() { return this.list<RecurringBill>("recurring"); }
  deleteRecurring(id: string) { return this.remove("recurring", id); }
  listTrips() { return this.list<Trip>("trips"); }
  async deleteTrip(id: string) {
    await this.db.runAsync("UPDATE expenses SET trip_id=NULL WHERE trip_id=?", id);
    await this.remove("trips", id);
  }

  async upsertSynced(rows: { expenses?: Expense[]; incomes?: Income[]; savingsEntries?: SavingsEntry[]; accounts?: TermAccount[]; loans?: Loan[]; holdings?: Holding[]; recurring?: RecurringBill[]; trips?: Trip[] }) {
    for (const e of rows.expenses ?? []) await this.addExpense(e);
    for (const i of rows.incomes ?? []) await this.addIncome(i);
    for (const s of rows.savingsEntries ?? []) await this.addSavings(s);
    for (const a of rows.accounts ?? []) await this.addAccount(a);
    for (const l of rows.loans ?? []) await this.addLoan(l);
    for (const h of rows.holdings ?? []) await this.addHolding(h);
    // After the expenses, so that a stored bill always has its links.
    for (const b of rows.recurring ?? []) await this.put("recurring", ["id", "description", "category", "amount", "currency", "amount_eur", "due_day", "start_month", "active", "notes"], [b.id, b.description, b.category, b.amount, b.currency, b.amount_eur, b.due_day ?? null, b.start_month ?? null, b.active ? 1 : 0, b.notes ?? null]);
    for (const t of rows.trips ?? []) await this.put("trips", ["id", "data"], [t.id, JSON.stringify(t)]);
  }
  async remapSyncedId(table: Table, fromId: string, toId: string) {
    if (!(TABLES as readonly string[]).includes(table)) throw new Error("invalid sync table");
    await this.db.runAsync(`UPDATE ${table} SET id=? WHERE id=? AND NOT EXISTS (SELECT 1 FROM ${table} WHERE id=?)`, toId, fromId, toId);
  }
}

export class SQLiteKV implements KV {
  private readonly db: SQLiteDatabase;
  constructor(db: SQLiteDatabase) { this.db = db; }
  async get(key: string) { return (await this.db.getFirstAsync<{ value: string }>("SELECT value FROM kv WHERE key=?", key))?.value ?? null; }
  async set(key: string, value: string) { await this.db.runAsync("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value); }
}
